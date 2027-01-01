"""Measure every star of one frame on an NVIDIA graphics card (GPU).

`batch_aperture_photometry.measure_frame_batch` measures a frame's stars on
the CPU. This file does the same measurement with one hand-written CUDA kernel
(a small program that runs on the card): one thread block measures one star.
On the project's GTX 1650 it takes about 20 ms for 5,800 stars, where the CPU
batch takes about 800 ms.

The kernel follows the CPU batch step for step, so the CPU batch is its
reference:

1. It re-centers the star on its brightness-weighted centroid in a small box,
   three times (the same refusals as `refine_star_centroid`). The local sky for
   each pass is the median of a cutout, found by sorting the cutout in shared
   memory (the small fast memory a block shares).
2. It adds up the pixels weighted by the area of each pixel inside the circle
   (the exact overlap), and finds the peak and the saturated pixels.
3. It finds the sky as the 3-sigma clipped median of the ring. The ring is
   sorted once, and each clipping pass only moves the two ends of the sorted
   run that is kept, because the pixels a pass keeps are always one run of the
   sorted ring.
4. With the frame's detected stars, it works out which bright neighbors light
   which ring pixels and leaves those pixels out, then finds the sky again.
   It also gives the nearest neighbor and whether the star is crowded.
5. It gives the flux and its error from the CCD equation.

The pixels are 32-bit floats on the card. The sorts of the ring and of the
deviations (the slowest steps) run in 32 bits, on the ring's pixels packed to
the front of shared memory so the sort holds about 300 values, not a whole
window. Positions, weights, the comparisons that clip pixels, the sums and
the statistics are computed in 64 bits, because the card's 64-bit speed is
only 1/32 of its 32-bit speed but these steps are short. The only 32-bit
rounding that reaches a result is that of a stored deviation (6e-8 of its
size). On the project machine the result differs from the CPU batch by less
than 0.01 of a flux error for every star (the test checks this).

The GPU runs in one process, the caller's. Do not call this from worker
processes: each would load its own copy of CUDA and the card's memory.

`measure_frame_batch_preferring_gpu` is the function callers use. It uses the
card when `gpu_photometry_is_available` says there is a usable one, and the
CPU batch otherwise. If anything on the card fails during a frame, it logs
one warning and measures that frame on the CPU.
"""

import logging
import math
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

from astrometricslib._internal.drivers import gpu as gpu_driver
from astrometricslib.foundation.errors import HardwareError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.warn_once import warn_once
from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    BATCH_WORKING_MEMORY_BYTES,
    FrameBatchMeasurement,
    ResolvedGeometry,
    find_star_pairs,
    measure_frame_batch,
    resolve_geometry,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    _SKY_CLIP_MAXIMUM_PASSES,
    _SKY_CLIP_SIGMA,
    _SKY_MINIMUM_PIXELS,
    CROWDING_MARGIN_PX,
    CROWDING_NEIGHBOR_PEAK_FRACTION,
    NEIGHBOR_PROFILE_WIDTH_PX,
)
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField
from astrometricslib.pipelines.shared.quality.saturation import DEFAULT_SATURATION_FLAG_THRESHOLD
from astrometricslib.pipelines.shared.quality.star_profile_fitting import MOFFAT_BETA_START
from astrometricslib.pipelines.shared.quality.star_ring import (
    STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE,
    STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE,
    STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX,
    STAR_RING_TARGET_MATCH_RADIUS_PX,
)
from astrometricslib.utilities.robust_statistics import MAD_TO_SIGMA

logger = logging.getLogger(__name__)

__all__ = [
    "GpuPhotometryUnavailableError",
    "gpu_photometry_is_available",
    "measure_frame_batch_on_gpu",
    "measure_frame_batch_preferring_gpu",
]

# The most values the kernel sorts in shared memory for one star. One block
# holds two 32-bit copies of that many values (8 bytes each: the values and
# their deviations), and a block may use 48 kB of shared memory by default, so
# 2,048 values (16 kB) leaves room for the block's other arrays.
# The reference setup needs 1,024 (a 27 by 27 ring window and a 31 by 31 sky
# cutout). A setup with a much wider star needs more, and then the CPU
# batch is used.
_MAXIMUM_SORT_SIZE = 2048

# The threads of one block. 256 is the size the kernel's reductions and sorts
# are written for (a power of two, a multiple of the 32-thread warp), and
# enough to give every pixel of the 11 by 11 aperture a thread of its own.
_THREADS_PER_BLOCK = 256

# Extra ring pixels allowed for when sizing the ring's sort. The grid of
# fractional positions is a sample, so the largest count over all positions
# may exceed the sampled one by a pixel or two; 8 leaves room.
_RING_COUNT_MARGIN = 8

_PARAMETER_COUNT = 19

_KERNEL_NAME = "aperture_batch"

_KERNEL_SOURCE = r"""
#define NT 256
#define INFF __int_as_float(0x7f800000)
#define INFD __longlong_as_double(0x7ff0000000000000LL)
#define NANVALUE __longlong_as_double(0x7ff8000000000000LL)
#define BW (2 * BOX + 1)
#define AW (2 * APH + 1)
#define RW (2 * RINGH + 1)
#define RINGPIXELS (RW * RW)
#define HUGEINT 2000000000

// Sort the first `size` values (a power of two) ascending.
template<typename V>
__device__ void bitonic(V* a, int size) {
    for (int k = 2; k <= size; k <<= 1) {
        for (int j = k >> 1; j > 0; j >>= 1) {
            for (int i = threadIdx.x; i < size; i += NT) {
                int partner = i ^ j;
                if (partner > i) {
                    bool ascending = ((i & k) == 0);
                    V x = a[i], y = a[partner];
                    if ((x > y) == ascending) { a[i] = y; a[partner] = x; }
                }
            }
            __syncthreads();
        }
    }
}

__device__ double block_sum(double v, double* red) {
    red[threadIdx.x] = v;
    __syncthreads();
    for (int s = NT / 2; s > 0; s >>= 1) {
        if (threadIdx.x < s) red[threadIdx.x] += red[threadIdx.x + s];
        __syncthreads();
    }
    double out = red[0];
    __syncthreads();
    return out;
}

__device__ double block_max(double v, double* red) {
    red[threadIdx.x] = v;
    __syncthreads();
    for (int s = NT / 2; s > 0; s >>= 1) {
        if (threadIdx.x < s) red[threadIdx.x] = fmax(red[threadIdx.x], red[threadIdx.x + s]);
        __syncthreads();
    }
    double out = red[0];
    __syncthreads();
    return out;
}

__device__ int block_sum_int(int v, int* ired) {
    ired[threadIdx.x] = v;
    __syncthreads();
    for (int s = NT / 2; s > 0; s >>= 1) {
        if (threadIdx.x < s) ired[threadIdx.x] += ired[threadIdx.x + s];
        __syncthreads();
    }
    int out = ired[0];
    __syncthreads();
    return out;
}

__device__ int block_min_int(int v, int* ired) {
    ired[threadIdx.x] = v;
    __syncthreads();
    for (int s = NT / 2; s > 0; s >>= 1) {
        if (threadIdx.x < s) ired[threadIdx.x] = min(ired[threadIdx.x], ired[threadIdx.x + s]);
        __syncthreads();
    }
    int out = ired[0];
    __syncthreads();
    return out;
}

// The smallest distance over the block, and the payload that went with it.
__device__ void block_nearest(double distance, double payload, double* red, double* redp,
                              double* out_distance, double* out_payload) {
    red[threadIdx.x] = distance;
    redp[threadIdx.x] = payload;
    __syncthreads();
    for (int s = NT / 2; s > 0; s >>= 1) {
        if (threadIdx.x < s && red[threadIdx.x + s] < red[threadIdx.x]) {
            red[threadIdx.x] = red[threadIdx.x + s];
            redp[threadIdx.x] = redp[threadIdx.x + s];
        }
        __syncthreads();
    }
    *out_distance = red[0];
    *out_payload = redp[0];
    __syncthreads();
}

// Antiderivative of sqrt(r^2 - u^2), with u clamped to [-r, r].
__device__ double arc_integral(double u, double r) {
    double c = fmin(fmax(u, -r), r);
    double root = sqrt(fmax(r * r - c * c, 0.0));
    return 0.5 * (c * root + r * r * asin(c / r));
}

// Area of the disk (radius r, centered on the origin) with X >= x and Y >= y.
__device__ double corner_area(double x, double y, double r) {
    double a = fmin(fmax(x, -r), r);
    double t = sqrt(fmax(r * r - y * y, 0.0));
    double lo = fmin(fmax(a, -t), t);
    double area = arc_integral(t, r) - arc_integral(lo, r) - y * (t - lo);
    if (y < 0.0) {
        area += 2.0 * (arc_integral(-t, r) - arc_integral(fmin(a, -t), r));
        area += 2.0 * (arc_integral(r, r) - arc_integral(fmax(a, t), r));
    }
    return area;
}

// Clip the sorted values s[0..valid) the way sigma_clipped_values does, and
// leave the result in out[0] (median), out[1] (standard deviation of the
// kept values) and out[2] (how many were kept). Needs valid >= MINPIX.
__device__ void clipped_statistics(const float* s, float* d, int valid, double* red, int* ired,
                                   double clip_sigma, double mad_to_sigma, double* out) {
    // The sort of the deviations runs in 32 bits, on values stored as 32-bit floats. The
    // median, the deviations and the comparisons that decide which pixels stay are worked
    // out in 64 bits, one subtraction each, so the only 32-bit rounding is the one of a stored
    // deviation (6e-8 of its size). The pixels are 32-bit floats already, and the sums
    // below stay in 64 bits.
    int lo = 0, hi = valid;
    for (int pass = 0; pass < CLIPPASSES; ++pass) {
        int n = hi - lo;
        double median = 0.5 * ((double)s[lo + (n - 1) / 2] + (double)s[lo + n / 2]);
        for (int i = threadIdx.x; i < SR; i += NT)
            d[i] = (i >= lo && i < hi) ? (float)fabs((double)s[i] - median) : INFF;
        __syncthreads();
        bitonic<float>(d, SR);
        double spread = mad_to_sigma * (0.5 * ((double)d[(n - 1) / 2] + (double)d[n / 2]));
        __syncthreads();
        if (!(spread > 0.0)) break;
        double limit = clip_sigma * spread;
        int kept = 0, first = HUGEINT;
        for (int i = lo + threadIdx.x; i < hi; i += NT) {
            if (fabs((double)s[i] - median) <= limit) { kept++; first = min(first, i); }
        }
        kept = block_sum_int(kept, ired);
        first = block_min_int(first, ired);
        if (kept == n || kept < MINPIX) break;
        lo = first;
        hi = first + kept;
    }
    int n = hi - lo;
    double part = 0.0;
    for (int i = lo + threadIdx.x; i < hi; i += NT) part += (double)s[i];
    double mean = block_sum(part, red) / (double)n;
    part = 0.0;
    for (int i = lo + threadIdx.x; i < hi; i += NT) {
        double delta = (double)s[i] - mean;
        part += delta * delta;
    }
    double squares = block_sum(part, red);
    if (threadIdx.x == 0) {
        out[0] = 0.5 * ((double)s[lo + (n - 1) / 2] + (double)s[lo + n / 2]);
        out[1] = (n > 1) ? sqrt(squares / (double)(n - 1)) : 0.0;
        out[2] = (double)n;
    }
    __syncthreads();
}

// Fill the front of s with the ring pixels of the star at (cx, cy) that are finite and,
// when use_mask != 0, not lit by a neighbor, and leave INF up to SR. The values are packed
// to the front, so the sort that follows has only SR values to order, not a whole window.
// Each thread takes RPT neighbouring window pixels, and a scan over the threads' counts
// gives each thread where to write. Counts come back through counts[0] (ring pixels by
// geometry), counts[1] (ring pixels kept by geometry, that is not lit) and counts[2]
// (finite kept pixels, now at the front of s).
__device__ void load_ring(const float* img, int W, long ix, long iy, double cx, double cy,
                          double inner_sq, double outer_sq, const double* nb_x, const double* nb_y,
                          const double* nb_radius, int first_neighbor, int last_neighbor,
                          int use_mask, float* s, int* ired, int* counts) {
    int ring = 0, kept = 0, mine_count = 0;
    float mine[RPT];
    for (int t = 0; t < RPT; ++t) {
        int i = threadIdx.x * RPT + t;
        if (i >= RINGPIXELS) break;
        int row = i / RW - RINGH, column = i % RW - RINGH;
        double px = (double)(ix + column), py = (double)(iy + row);
        double ox = px - cx, oy = py - cy;
        double squared = oy * oy + ox * ox;
        if (squared >= inner_sq && squared < outer_sq) {
            ring++;
            bool lit = false;
            if (use_mask) {
                for (int j = first_neighbor; j < last_neighbor && !lit; ++j) {
                    double radius = nb_radius[j];
                    if (radius >= 0.0) {
                        double dx = px - nb_x[j], dy = py - nb_y[j];
                        lit = (dx * dx + dy * dy) <= radius * radius;
                    }
                }
            }
            if (!lit) {
                kept++;
                float v = img[(iy + row) * (long)W + ix + column];
                if (isfinite(v)) mine[mine_count++] = v;
            }
        }
    }
    // Inclusive scan of the counts, then each thread's first slot is the scan minus its count.
    ired[threadIdx.x] = mine_count;
    __syncthreads();
    for (int offset = 1; offset < NT; offset <<= 1) {
        int add = (threadIdx.x >= offset) ? ired[threadIdx.x - offset] : 0;
        __syncthreads();
        ired[threadIdx.x] += add;
        __syncthreads();
    }
    const int first_slot = ired[threadIdx.x] - mine_count;
    const int valid = ired[NT - 1];
    __syncthreads();
    for (int t = 0; t < mine_count; ++t) s[first_slot + t] = mine[t];
    for (int i = valid + threadIdx.x; i < SR; i += NT) s[i] = INFF;
    __syncthreads();
    counts[0] = block_sum_int(ring, ired);
    counts[1] = block_sum_int(kept, ired);
    counts[2] = valid;
    __syncthreads();
}

extern "C" __global__ void aperture_batch(
    const float* img, const float* raw, const float* flat, int has_flat, int H, int W, const double* prm,
    const double* seed_x, const double* seed_y, const int* refine,
    const int* nb_first, const double* nb_x, const double* nb_y, const double* nb_peak,
    double* nb_radius, int has_neighbors,
    double* out_x, double* out_y, int* out_refined, int* out_measured, double* out_flux,
    double* out_error, double* out_sky, double* out_sigma, double* out_peak, int* out_saturated,
    double* out_nearest_distance, double* out_nearest_ratio, double* out_masked_fraction,
    int* out_crowded)
{
    __shared__ float s[NS];
    __shared__ float d[SR];
    __shared__ double red[NT];
    __shared__ double redp[NT];
    __shared__ int ired[NT];
    __shared__ double profile[MAXLEN];
    __shared__ double stat_first[3];
    __shared__ double stat_final[3];
    __shared__ int counts[3];
    const int star = blockIdx.x;
    const int tid = threadIdx.x;
    const double saturation = prm[0], gain = prm[1], read_noise = prm[2], dark = prm[3];
    const double radius = prm[4], inner = prm[5], outer = prm[6], max_shift = prm[7];
    const double min_snr = prm[8], mask_multiple = prm[9], alpha = prm[10], beta = prm[11];
    const double match_radius = prm[12], search_radius = prm[13];
    const double crowd_margin = prm[14], crowd_fraction = prm[15], saturation_share = prm[16];
    const double clip_sigma = prm[17], mad_to_sigma = prm[18];

    // 1. Re-center on the centroid.
    double cx = seed_x[star], cy = seed_y[star];
    int refined = 0;
    if (refine[star]) {
        bool ok = isfinite(cx) && isfinite(cy);
        for (int pass = 0; pass < PASSES && ok; ++pass) {
            long ix = (long)rint(cx), iy = (long)rint(cy);
            if (ix - BOX < 0 || iy - BOX < 0 || ix + BOX + 1 > W || iy + BOX + 1 > H) { ok = false; break; }
            int bad = 0;
            for (int i = tid; i < BW * BW; i += NT) {
                const long at = (iy - BOX + i / BW) * (long)W + ix - BOX + i % BW;
                if (!isfinite(img[at]) || (double)raw[at] >= saturation) bad = 1;
            }
            if (block_sum_int(bad, ired) > 0) { ok = false; break; }
            long x0 = max(0L, ix - SKYHW), x1 = min((long)W, ix + SKYHW + 1);
            long y0 = max(0L, iy - SKYHW), y1 = min((long)H, iy + SKYHW + 1);
            long cutout_width = x1 - x0;
            int cutout_count = (int)(cutout_width * (y1 - y0));
            int nonfinite = 0;
            for (int i = tid; i < NS; i += NT) {
                float v = INFF;
                if (i < cutout_count) {
                    v = img[(y0 + i / cutout_width) * (long)W + x0 + i % cutout_width];
                    if (!isfinite(v)) { nonfinite = 1; v = INFF; }
                }
                s[i] = v;
            }
            if (block_sum_int(nonfinite, ired) > 0) { ok = false; break; }
            bitonic<float>(s, NS);
            double sky = 0.5 * ((double)s[(cutout_count - 1) / 2] + (double)s[cutout_count / 2]);
            double total = 0.0, along_x = 0.0, along_y = 0.0;
            for (int i = tid; i < BW * BW; i += NT) {
                int by = i / BW, bx = i % BW;
                double weight = fmax((double)img[(iy - BOX + by) * (long)W + ix - BOX + bx] - sky, 0.0);
                total += weight;
                along_x += weight * (double)bx;
                along_y += weight * (double)by;
            }
            total = block_sum(total, red);
            along_x = block_sum(along_x, red);
            along_y = block_sum(along_y, red);
            if (!(total > 0.0) || total < 1.0e-30) { ok = false; break; }
            cx = (double)(ix - BOX) + along_x / total;
            cy = (double)(iy - BOX) + along_y / total;
        }
        if (ok && hypot(cx - seed_x[star], cy - seed_y[star]) > max_shift) ok = false;
        if (ok) refined = 1;
        else { cx = seed_x[star]; cy = seed_y[star]; }
    }
    const long ix = (long)rint(isfinite(cx) ? cx : 0.0), iy = (long)rint(isfinite(cy) ? cy : 0.0);
    const bool measurable = isfinite(cx) && isfinite(cy) && ix - RINGH >= 0 && ix + RINGH < W
                            && iy - RINGH >= 0 && iy + RINGH < H;
    if (tid == 0) {
        out_x[star] = cx; out_y[star] = cy; out_refined[star] = refined;
        out_measured[star] = measurable ? 1 : 0;
        out_flux[star] = 0.0; out_error[star] = 0.0; out_sky[star] = NANVALUE;
        out_sigma[star] = NANVALUE; out_peak[star] = NANVALUE; out_saturated[star] = 0;
        out_nearest_distance[star] = NANVALUE; out_nearest_ratio[star] = NANVALUE;
        out_masked_fraction[star] = 0.0; out_crowded[star] = 0;
    }
    if (!measurable) return;

    // 2. The aperture: exact overlap weights, peak and saturation.
    double sum_part = 0.0, square_part = 0.0, flat_part = 0.0, peak_part = -INFD, raw_peak_part = -INFD;
    int circle_pixels = 0, saturated_pixels = 0, any_nan = 0;
    for (int i = tid; i < AW * AW; i += NT) {
        int row = i / AW - APH, column = i % AW - APH;
        const long at = (iy + row) * (long)W + ix + column;
        float v = img[at];
        double ox = (double)(ix + column) - cx, oy = (double)(iy + row) - cy;
        double far_corner = hypot(fabs(ox) + 0.5, fabs(oy) + 0.5);
        double near_corner = hypot(fmax(fabs(ox) - 0.5, 0.0), fmax(fabs(oy) - 0.5, 0.0));
        double weight = 0.0;
        if (far_corner <= radius) weight = 1.0;
        else if (near_corner < radius) {
            double left = ox - 0.5, right = left + 1.0, bottom = oy - 0.5, top = bottom + 1.0;
            weight = corner_area(left, bottom, radius) - corner_area(right, bottom, radius)
                   - corner_area(left, top, radius) + corner_area(right, top, radius);
        }
        sum_part += weight * (double)v;
        square_part += weight * weight;
        if (has_flat) {
            const float share = flat[at];
            flat_part += weight * (isfinite(share) ? (double)share : 1.0);
        }
        if (oy * oy + ox * ox < radius * radius) {
            circle_pixels++;
            if ((double)raw[at] >= saturation) saturated_pixels++;
            if (v != v) any_nan = 1;
            peak_part = fmax(peak_part, (double)v);
            raw_peak_part = fmax(raw_peak_part, (double)raw[at]);
        }
    }
    const double flux_sum = block_sum(sum_part, red);
    const double squared_weights = block_sum(square_part, red);
    const double flat_sum = block_sum(flat_part, red);
    double peak = block_max(peak_part, red);
    double raw_peak = block_max(raw_peak_part, red);
    circle_pixels = block_sum_int(circle_pixels, ired);
    saturated_pixels = block_sum_int(saturated_pixels, ired);
    if (block_sum_int(any_nan, ired) > 0) { peak = NANVALUE; raw_peak = NANVALUE; }
    const double area = 3.141592653589793 * radius * radius;
    // The star's gain: the flat's mean over its own circle.
    const double star_gain = has_flat ? gain * (flat_sum / area) : gain;

    // 3. The sky: the clipped median of the whole ring.
    const double inner_sq = inner * inner, outer_sq = outer * outer;
    const int first_neighbor = has_neighbors ? nb_first[star] : 0;
    const int last_neighbor = has_neighbors ? nb_first[star + 1] : 0;
    load_ring(img, W, ix, iy, cx, cy, inner_sq, outer_sq, nb_x, nb_y, nb_radius, first_neighbor,
              last_neighbor, 0, s, ired, counts);
    const int ring_pixels = counts[0];
    const int ring_valid = counts[2];
    const bool first_ok = ring_valid >= MINPIX;
    if (first_ok) {
        bitonic<float>(s, SR);
        clipped_statistics(s, d, ring_valid, red, ired, clip_sigma, mad_to_sigma, stat_first);
    }
    bool final_ok = first_ok;
    for (int i = tid; i < 3; i += NT) stat_final[i] = stat_first[i];
    __syncthreads();
    double masked_fraction = 0.0;
    double own_peak = NANVALUE, nearest_distance = INFD, nearest_peak = NANVALUE;

    // 4. Neighbors: the nearest, the star's own detection and the mask.
    if (has_neighbors) {
        double own_d = INFD, own_p = NANVALUE, near_d = INFD, near_p = NANVALUE;
        for (int j = first_neighbor + tid; j < last_neighbor; j += NT) {
            double distance = hypot(nb_x[j] - cx, nb_y[j] - cy);
            if (distance <= match_radius && distance < own_d) { own_d = distance; own_p = nb_peak[j]; }
            if (distance >= match_radius && distance <= search_radius && distance < near_d) {
                near_d = distance; near_p = nb_peak[j];
            }
        }
        double found_d, found_p;
        block_nearest(own_d, own_p, red, redp, &found_d, &found_p);
        if (found_d < INFD && isfinite(found_p)) own_peak = found_p;
        block_nearest(near_d, near_p, red, redp, &found_d, &found_p);
        if (found_d < INFD) { nearest_distance = found_d; nearest_peak = found_p; }

        if (first_ok) {
            double target_peak = isfinite(own_peak) ? own_peak : (peak - stat_first[0]);
            double sky_noise = stat_first[1];
            double box_width = ceil(cx + outer + 0.5) - floor(cx - outer + 0.5);
            double box_height = ceil(cy + outer + 0.5) - floor(cy - outer + 0.5);
            int length = (int)fmax(box_width, box_height) + 2;
            for (int i = tid; i < MAXLEN; i += NT)
                profile[i] = pow(1.0 + ((double)i / alpha) * ((double)i / alpha), -beta);
            __syncthreads();
            bool applicable = target_peak > 0.0 && sky_noise > 0.0;
            for (int j = first_neighbor + tid; j < last_neighbor; j += NT) {
                double result = -1.0;
                double peak_j = nb_peak[j];
                double distance = hypot(nb_x[j] - cx, nb_y[j] - cy);
                if (applicable && isfinite(peak_j) && distance > match_radius && distance <= search_radius) {
                    double clamped = fmin(distance, (double)(length - 1));
                    int low = (int)floor(clamped);
                    double glow;
                    if (distance >= (double)(length - 1)) glow = target_peak * profile[length - 1];
                    else {
                        double env_low = target_peak * profile[low];
                        double env_high = target_peak * profile[low + 1];
                        glow = (env_high - env_low) * (distance - (double)low) + env_low;
                    }
                    double height = peak_j - glow;
                    if (height >= min_snr * sky_noise) {
                        double threshold = (mask_multiple * sky_noise) * target_peak / height;
                        int mask_radius = length - 1;
                        for (int k = 0; k < length; ++k) {
                            if (target_peak * profile[k] < threshold) { mask_radius = k; break; }
                        }
                        result = (double)mask_radius;
                    }
                }
                nb_radius[j] = result;
            }
            __syncthreads();
            load_ring(img, W, ix, iy, cx, cy, inner_sq, outer_sq, nb_x, nb_y, nb_radius, first_neighbor,
                      last_neighbor, 1, s, ired, counts);
            const int ring_by_geometry = counts[0], kept_by_geometry = counts[1], kept_valid = counts[2];
            if (ring_by_geometry > 0)
                masked_fraction = 1.0 - (double)kept_by_geometry / (double)ring_by_geometry;
            if (kept_by_geometry >= MINPIX && kept_by_geometry < ring_by_geometry) {
                if (kept_valid >= MINPIX) {
                    bitonic<float>(s, SR);
                    clipped_statistics(s, d, kept_valid, red, ired, clip_sigma, mad_to_sigma, stat_final);
                    final_ok = true;
                } else {
                    final_ok = false;
                }
            }
        }
    }

    // The sky of the star. With too few usable ring pixels, the loop's rule is
    // the plain median of the ring, or NaN when a ring pixel is not finite.
    double sky = stat_final[0], sky_sigma = stat_final[1], sky_count = stat_final[2];
    if (!final_ok) {
        load_ring(img, W, ix, iy, cx, cy, inner_sq, outer_sq, nb_x, nb_y, nb_radius, first_neighbor,
                  last_neighbor, 0, s, ired, counts);
        bitonic<float>(s, SR);
        const int all_valid = counts[2];
        sky = (counts[0] > 0 && all_valid == counts[0])
                  ? 0.5 * ((double)s[(all_valid - 1) / 2] + (double)s[all_valid / 2])
                  : NANVALUE;
        sky_sigma = NANVALUE;
        sky_count = (double)counts[0];
    }

    // 5. Crowding, then the results of the star.
    int crowded = 0;
    double crowd_own = isfinite(own_peak) ? own_peak : (peak - sky);
    if (has_neighbors && crowd_own == crowd_own) {
        for (int j = first_neighbor + tid; j < last_neighbor; j += NT) {
            double distance = hypot(nb_x[j] - cx, nb_y[j] - cy);
            double peak_j = nb_peak[j];
            if (distance >= match_radius && distance <= search_radius
                && distance <= radius + crowd_margin && isfinite(peak_j)
                && peak_j >= crowd_fraction * fmax(crowd_own, 0.0))
                crowded = 1;
        }
    }
    crowded = block_sum_int(crowded, ired);
    if (tid == 0) {
        double net = flux_sum - area * sky;
        double source_e = fmax(net, 0.0) * star_gain;
        double background_e = fmax(sky, 0.0) * star_gain + read_noise * read_noise + dark;
        double variance = source_e + squared_weights * background_e;
        // The sky is a median: pi / 2 times the variance of a mean.
        if (sky_count > 0.0)
            variance += 0.5 * 3.141592653589793 * (area * area / sky_count) * background_e;
        out_flux[star] = net;
        out_error[star] = sqrt(variance) / star_gain;
        out_sky[star] = sky;
        out_sigma[star] = sky_sigma;
        out_peak[star] = raw_peak;
        out_saturated[star] = (circle_pixels > 0
                               && (double)saturated_pixels / (double)circle_pixels
                                      >= saturation_share) ? 1 : 0;
        out_masked_fraction[star] = masked_fraction;
        if (has_neighbors && nearest_distance < INFD) {
            out_nearest_distance[star] = nearest_distance;
            out_nearest_ratio[star] = (crowd_own > 0.0) ? nearest_peak / crowd_own : INFD;
        }
        out_crowded[star] = (crowded > 0) ? 1 : 0;
    }
}
"""


class GpuPhotometryUnavailableError(HardwareError):
    """Raised when the GPU cannot measure this frame, so the CPU must."""


def _next_power_of_two(value: int) -> int:
    """Round a whole number up to a power of two.

    Parameters
    ----------
    value : `int`
        A positive whole number.

    Returns
    -------
    result : `int`
        The smallest power of two that is at least `value`.
    """
    return 1 << max(0, (value - 1).bit_length())


def _ring_sort_size(geometry: ResolvedGeometry) -> int:
    """Give the size of the sort that holds the ring's pixels.

    The ring holds about pi * (outer^2 - inner^2) pixels, and a few more or
    fewer as the star's fraction of a pixel moves the circle's edge. The count
    is taken for a grid of fractional positions, with a margin, and rounded up
    to a power of two (the sort needs one).

    Parameters
    ----------
    geometry : `ResolvedGeometry`
        The ring's radii and window.

    Returns
    -------
    size : `int`
        A power of two, at least the number of pixels any ring can hold.
    """
    half = geometry.window_half_width
    offsets = np.arange(-half, half + 1)
    fractions = np.linspace(-0.5, 0.5, 21)
    most = 0
    for fraction_x in fractions:
        for fraction_y in fractions:
            squared = (offsets[None, :] - fraction_x) ** 2 + (offsets[:, None] - fraction_y) ** 2
            inside = (squared >= geometry.annulus_inner_px**2) & (squared < geometry.annulus_outer_px**2)
            most = max(most, int(inside.sum()))
    return _next_power_of_two(max(most + _RING_COUNT_MARGIN, 2))


def _kernel_defines(geometry: ResolvedGeometry) -> tuple[tuple[str, int], ...]:
    """Give the compile-time sizes the kernel needs for these radii.

    Parameters
    ----------
    geometry : `ResolvedGeometry`
        The run's radii and window sizes.

    Returns
    -------
    defines : `tuple` [`tuple` [`str`, `int`], ...]
        The ``(name, value)`` pairs for `gpu_driver.compile_kernel`.

    Raises
    ------
    GpuPhotometryUnavailableError
        If the sizes need more shared memory than a block has.
    """
    ring_pixels = (2 * geometry.window_half_width + 1) ** 2
    cutout_pixels = (2 * geometry.sky_cutout_half_width + 1) ** 2
    sort_size = _next_power_of_two(max(ring_pixels, cutout_pixels, _THREADS_PER_BLOCK))
    if sort_size > _MAXIMUM_SORT_SIZE:
        raise GpuPhotometryUnavailableError(
            f"The star's window needs a sort of {sort_size} values, more than the card's shared memory holds."
        )
    ring_sort_size = min(_ring_sort_size(geometry), sort_size)
    return (
        ("BOX", geometry.box_half_width),
        ("SKYHW", geometry.sky_cutout_half_width),
        ("APH", geometry.aperture_half_width),
        ("RINGH", geometry.window_half_width),
        ("NS", sort_size),
        ("SR", ring_sort_size),
        ("RPT", -(-ring_pixels // _THREADS_PER_BLOCK)),
        ("MAXLEN", 2 * geometry.window_half_width + 8),
        ("PASSES", geometry.refinement_passes),
        ("CLIPPASSES", _SKY_CLIP_MAXIMUM_PASSES),
        ("MINPIX", _SKY_MINIMUM_PIXELS),
    )


def gpu_photometry_is_available(geometry: ResolvedGeometry | None = None) -> bool:
    """Say whether the GPU can measure frames with these radii.

    This is the probe. It is true only when CuPy imports, a CUDA device is
    found and the kernel compiles for it.

    Parameters
    ----------
    geometry : `ResolvedGeometry`, optional
        The radii and windows. By default the declared values.

    Returns
    -------
    available : `bool`
        `True` when `measure_frame_batch_on_gpu` can run.
    """
    try:
        defines = _kernel_defines(geometry if geometry is not None else resolve_geometry())
    except GpuPhotometryUnavailableError:
        return False
    return gpu_driver.compile_kernel(_KERNEL_SOURCE, _KERNEL_NAME, defines) is not None


def _parameter_vector(
    geometry: ResolvedGeometry,
    saturation_threshold_adu: float,
    noise: DetectorNoise,
    dark_current_e_per_pixel: float,
) -> np.ndarray:
    """Collect the numbers the kernel takes as one array of 64-bit floats.

    Parameters
    ----------
    geometry : `ResolvedGeometry`
        The radii and window sizes.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated.
    noise : `DetectorNoise`
        The gain and read noise.
    dark_current_e_per_pixel : `float`
        Dark current per pixel over the exposure, in electrons.

    Returns
    -------
    parameters : `numpy.ndarray`
        The kernel's parameter array, in the order the kernel reads it.
    """
    star_width = float(resolve(NEIGHBOR_PROFILE_WIDTH_PX).value)
    alpha = star_width / (2.0 * math.sqrt(2.0 ** (1.0 / MOFFAT_BETA_START) - 1.0))
    search = geometry.annulus_outer_px + float(resolve(STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX).value)
    values = [
        saturation_threshold_adu,
        noise.gain_e_per_adu,
        noise.read_noise_e,
        dark_current_e_per_pixel,
        geometry.radius_px,
        geometry.annulus_inner_px,
        geometry.annulus_outer_px,
        geometry.max_shift_px,
        float(resolve(STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE).value),
        float(resolve(STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE).value),
        alpha,
        MOFFAT_BETA_START,
        float(resolve(STAR_RING_TARGET_MATCH_RADIUS_PX).value),
        search,
        float(resolve(CROWDING_MARGIN_PX).value),
        float(resolve(CROWDING_NEIGHBOR_PEAK_FRACTION).value),
        float(resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value),
        _SKY_CLIP_SIGMA,
        MAD_TO_SIGMA,
    ]
    return np.array(values, dtype=np.float64)


def _gpu_bytes_per_star(
    geometry: ResolvedGeometry, detection_count: int, frame_shape: tuple[int, int]
) -> int:
    """Estimate the bytes one star needs on the host and the card in one chunk.

    Parameters
    ----------
    geometry : `ResolvedGeometry`
        The search radius comes from the ring's outer radius.
    detection_count : `int`
        How many detected stars the frame has.
    frame_shape : `tuple` [`int`, `int`]
        The frame's rows and columns.

    Returns
    -------
    bytes_per_star : `int`
        Seed positions, flags and the 14 output arrays (8 bytes each), plus
        the star's share of the neighbor lists (a whole-number offset and
        five 8-byte numbers per neighbor, on the host and the card).
    """
    search = (
        geometry.annulus_outer_px
        + float(resolve(STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX).value)
        + geometry.max_shift_px
    )
    density = detection_count / max(frame_shape[0] * frame_shape[1], 1)
    neighbors_per_star = math.pi * search**2 * density
    return int(8 * (3 + 14) + 2 * (4 + 5 * 8) * (neighbors_per_star + 1)) + 1


def measure_frame_batch_on_gpu(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    refine_centroid: np.ndarray,
    *,
    saturation_threshold_adu: float,
    noise: DetectorNoise | None = None,
    dark_current_e_per_pixel: float = 0.0,
    neighbors: NeighborField | None = None,
    radius: float | None = None,
    annulus_inner: float | None = None,
    annulus_outer: float | None = None,
    raw: np.ndarray | None = None,
    flat: np.ndarray | None = None,
) -> FrameBatchMeasurement:
    """Measure all the stars of one frame on the GPU, in the order given.

    The arguments and the result are those of
    `batch_aperture_photometry.measure_frame_batch`. The frame goes to the
    card as 32-bit floats, once per call. The stars go in chunks sized by
    `BATCH_WORKING_MEMORY_BYTES`.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame, shape ``(ny, nx)``, in ADU. A 32-bit float frame is sent as
        it is, any other type is converted. It must hold no NaN or infinite
        pixel inside the stars' windows, or those stars are measured as the
        CPU batch would only up to the pixels it leaves out.
    x, y, refine_centroid : `numpy.ndarray`
        Each star's position and whether to re-center it.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated.
    noise : `DetectorNoise`, optional
        The gain and read noise.
    dark_current_e_per_pixel : `float`, optional
        Dark current per pixel over the exposure, in electrons.
    neighbors : `NeighborField`, optional
        The frame's detected stars.
    radius, annulus_inner, annulus_outer : `float`, optional
        The circle's radius and the ring's radii, in pixels.
    raw : `numpy.ndarray`, optional
        The raw frame of a calibrated `data`, for the peak and the saturation
        tests. By default `data` is the raw frame.
    flat : `numpy.ndarray`, optional
        The flat `data` was divided by, for each star's gain.

    Returns
    -------
    measurement : `FrameBatchMeasurement`
        One entry per star, in the order given.

    Raises
    ------
    GpuPhotometryUnavailableError
        If there is no usable GPU or the radii need more shared memory than
        the card has.
    ValueError
        If the position arrays do not have one length.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    refine = np.asarray(refine_centroid, dtype=bool)
    if not (x.shape == y.shape == refine.shape and x.ndim == 1):
        raise ValueError("x, y and refine_centroid must be one-dimensional arrays of the same length")
    geometry = resolve_geometry(radius, annulus_inner, annulus_outer)
    kernel = gpu_driver.compile_kernel(_KERNEL_SOURCE, _KERNEL_NAME, _kernel_defines(geometry))
    if kernel is None:
        raise GpuPhotometryUnavailableError("There is no usable GPU.")
    cupy = gpu_driver.cupy
    detector_noise = noise if noise is not None else DetectorNoise()
    frame_device = cupy.asarray(np.ascontiguousarray(data, dtype=np.float32))
    raw_device = frame_device if raw is None else cupy.asarray(np.ascontiguousarray(raw, dtype=np.float32))
    flat_device = None if flat is None else cupy.asarray(np.ascontiguousarray(flat, dtype=np.float32))
    parameters = cupy.asarray(
        _parameter_vector(geometry, saturation_threshold_adu, detector_noise, dark_current_e_per_pixel)
    )
    has_detections = neighbors is not None and len(neighbors.positions) > 0
    tree = cKDTree(neighbors.positions) if has_detections else None
    search = (
        geometry.annulus_outer_px
        + float(resolve(STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX).value)
        + geometry.max_shift_px
    )
    per_star = _gpu_bytes_per_star(
        geometry, len(neighbors.positions) if has_detections else 0, tuple(data.shape)
    )
    stars_per_chunk = max(1, int(resolve(BATCH_WORKING_MEMORY_BYTES).value) // per_star)

    names = list(FrameBatchMeasurement.__dataclass_fields__)
    pieces: list[dict[str, np.ndarray]] = []
    for start in range(0, len(x), stars_per_chunk):
        chunk = slice(start, start + stars_per_chunk)
        pieces.append(
            _measure_chunk_on_gpu(
                kernel,
                cupy,
                frame_device,
                raw_device,
                flat_device,
                parameters,
                x[chunk],
                y[chunk],
                refine[chunk],
                neighbors if has_detections else None,
                tree,
                search,
            )
        )
    if not pieces:
        return FrameBatchMeasurement(**{name: np.zeros(0) for name in names})
    return FrameBatchMeasurement(**{
        name: np.concatenate([piece[name] for piece in pieces]) for name in names
    })


def _measure_chunk_on_gpu(
    kernel: Any,
    cupy: Any,
    frame_device: Any,
    raw_device: Any,
    flat_device: Any,
    parameters: Any,
    x: np.ndarray,
    y: np.ndarray,
    refine: np.ndarray,
    detections: NeighborField | None,
    tree: cKDTree | None,
    search_radius: float,
) -> dict[str, np.ndarray]:
    """Run the kernel on one chunk of stars and bring the answers back.

    Parameters
    ----------
    kernel : `cupy.RawKernel`
        The compiled kernel.
    cupy : `module`
        The CuPy module, from the probe.
    frame_device : `cupy.ndarray`
        The frame on the card.
    raw_device : `cupy.ndarray`
        The raw frame on the card, `frame_device` when nothing calibrates it.
    flat_device : `cupy.ndarray` or `None`
        The flat on the card.
    parameters : `cupy.ndarray`
        The kernel's parameter array on the card.
    x, y, refine : `numpy.ndarray`
        The chunk's positions and centroid flags.
    detections : `NeighborField` or `None`
        The frame's detected stars.
    tree : `scipy.spatial.cKDTree` or `None`
        A search tree over the detections.
    search_radius : `float`
        How far from a start position to list detections: the ring's outer
        radius, the neighbor search margin and the largest centroid move.

    Returns
    -------
    fields : `dict` [`str`, `numpy.ndarray`]
        One array per field of `FrameBatchMeasurement`.
    """
    count = len(x)
    height, width = frame_device.shape
    if detections is not None and tree is not None:
        star, detection, _ = find_star_pairs(x, y, detections, tree, search_radius)
        first = np.concatenate([[0], np.cumsum(np.bincount(star, minlength=count))]).astype(np.int32)
        neighbor_x = np.ascontiguousarray(detections.positions[detection, 0])
        neighbor_y = np.ascontiguousarray(detections.positions[detection, 1])
        neighbor_peak = np.ascontiguousarray(detections.peaks[detection], dtype=np.float64)
        has_neighbors = 1
    else:
        first = np.zeros(count + 1, dtype=np.int32)
        neighbor_x = neighbor_y = neighbor_peak = np.zeros(1)
        has_neighbors = 0

    outputs = {
        "x": cupy.empty(count, cupy.float64),
        "y": cupy.empty(count, cupy.float64),
        "centroid_refined": cupy.empty(count, cupy.int32),
        "was_measured": cupy.empty(count, cupy.int32),
        "flux_adu": cupy.empty(count, cupy.float64),
        "flux_error_adu": cupy.empty(count, cupy.float64),
        "sky_adu_per_pixel": cupy.empty(count, cupy.float64),
        "sky_sigma_adu": cupy.empty(count, cupy.float64),
        "peak_adu": cupy.empty(count, cupy.float64),
        "is_saturated": cupy.empty(count, cupy.int32),
        "nearest_neighbor_distance_px": cupy.empty(count, cupy.float64),
        "nearest_neighbor_flux_ratio": cupy.empty(count, cupy.float64),
        "masked_sky_fraction": cupy.empty(count, cupy.float64),
        "crowded": cupy.empty(count, cupy.int32),
    }
    neighbor_radius = cupy.empty(max(len(neighbor_x), 1), cupy.float64)
    kernel(
        (count,),
        (_THREADS_PER_BLOCK,),
        (
            frame_device,
            raw_device,
            frame_device if flat_device is None else flat_device,
            np.int32(flat_device is not None),
            np.int32(height),
            np.int32(width),
            parameters,
            cupy.asarray(x),
            cupy.asarray(y),
            cupy.asarray(refine.astype(np.int32)),
            cupy.asarray(first),
            cupy.asarray(neighbor_x),
            cupy.asarray(neighbor_y),
            cupy.asarray(neighbor_peak),
            neighbor_radius,
            np.int32(has_neighbors),
            *outputs.values(),
        ),
    )
    host = {name: cupy.asnumpy(array) for name, array in outputs.items()}
    for name in ("centroid_refined", "was_measured", "is_saturated", "crowded"):
        host[name] = host[name].astype(bool)
    return host


def measure_frame_batch_preferring_gpu(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    refine_centroid: np.ndarray,
    *,
    saturation_threshold_adu: float,
    noise: DetectorNoise | None = None,
    dark_current_e_per_pixel: float = 0.0,
    neighbors: NeighborField | None = None,
    radius: float | None = None,
    annulus_inner: float | None = None,
    annulus_outer: float | None = None,
    raw: np.ndarray | None = None,
    flat: np.ndarray | None = None,
) -> FrameBatchMeasurement:
    """Measure a frame on the GPU when there is one, and on the CPU otherwise.

    This is the function a run calls for each frame, in the run's own
    process. If the card is missing, the kernel does not compile, or CuPy
    raises any error during the frame (an exhausted card, a driver fault),
    this logs one warning and measures the frame with the CPU batch.

    Parameters
    ----------
    data, x, y, refine_centroid, saturation_threshold_adu, noise
    dark_current_e_per_pixel, neighbors, radius, annulus_inner, annulus_outer
    raw, flat
        As in `measure_frame_batch`.

    Returns
    -------
    measurement : `FrameBatchMeasurement`
        One entry per star, in the order given.
    """
    arguments = {
        "saturation_threshold_adu": saturation_threshold_adu,
        "noise": noise,
        "dark_current_e_per_pixel": dark_current_e_per_pixel,
        "neighbors": neighbors,
        "radius": radius,
        "annulus_inner": annulus_inner,
        "annulus_outer": annulus_outer,
        "raw": raw,
        "flat": flat,
    }
    if gpu_driver.HAS_CUPY and gpu_driver.count_cuda_devices() > 0:
        try:
            return measure_frame_batch_on_gpu(data, x, y, refine_centroid, **arguments)
        except GpuPhotometryUnavailableError as error:
            warn_once(logger, f"Photometry measures on the CPU: {error}")
        except gpu_driver.GPU_ERRORS as error:
            warn_once(
                logger, f"The GPU failed while measuring a frame ({error}). Photometry measures on the CPU."
            )
    return measure_frame_batch(data, x, y, refine_centroid, **arguments)
