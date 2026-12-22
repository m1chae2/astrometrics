# Spectroscopy data files

This folder holds the data files that the spectroscopy pipeline reads: published reference spectra, and measurements of the camera, grating and telescope. A file made for one camera names that camera, so a second camera needs its own files.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Files

| File | Purpose |
| --- | --- |
| `a0v.txt`, `g2v.txt` and the other files named after a type | 90 reference spectra: 34 dwarf stars and 56 giants and supergiants |
| `atmospheric_extinction_kpno.txt` | How much the air dims each color |
| `instrument_response_<camera>.json` | How much light the equipment passes at each color |
| `line_spread_<camera>.json` | How much the equipment blurs a spectrum at each color |
| `cross_trail_blur_<camera>.json` | The shape of a spectrum trail from side to side, used to estimate a neighbor's light |
| `class_gap_against_snr_<camera>.json` | How much signal is needed to tell two spectral classes apart |

## Reference spectra

- **Source.** Pickles, A.J. 1998, "A Stellar Spectral Flux Library: 1150 to 25000 Å", *Publications of the Astronomical Society of the Pacific*, 110, 863, from the [CDS archive](https://cdsarc.cds.unistra.fr/ftp/J/PASP/110/863/). The dwarfs were downloaded on 2026-09-19 and the giants on 2026-09-24.
- **Conversion.** Each file comes from the `.dat.gz` file of the same type. The columns have fixed widths and must be cut by position, because some values touch. Only the wavelength (columns 1 to 7) and the average flux (columns 8 to 17) are kept, from 3000 to 10,000 Å. The values are not changed.
- **Zeros.** The coolest dwarfs have some zeros in the blue, where the source has no data. The comparison does not use that range.
- **Left out.** Two very cool giants, `m9iii` and `m10iii`, have negative values in the source. Metal-rich and metal-poor stars, subgiants and two types that repeat others are left out too.
- **Names.** `b12iii` means B1-2 III, and `k34ii` means K3-4 II. There are few bright giants (class II), so their match is rough.
- **File type.** The files end in `.txt` because Git LFS stores every `.csv` file elsewhere, and the automatic tests do not fetch those.
- **License.** No license was found for these spectra, so credit the paper and CDS. The [third-party notices](../../../../THIRD_PARTY_NOTICES.md#files-in-this-repository) say what was checked.

## The air

The curve is the mean one of Kitt Peak National Observatory, from `noao/lib/onedstds/kpnoextinct.dat` of [IRAF](https://github.com/iraf-community/iraf), downloaded on 2026-10-10. The last four rows of the source are left out, because IRAF marks them as measured elsewhere. IRAF's [notice](../../../../THIRD_PARTY_NOTICES.md#iraf-notice) must stay with every copy of the file.

## Measurements of the equipment

Each file has a note that says which frames it was made from. They fit one camera, grating and telescope, and must be made again when any of these changes.

- **Response.** Made from Vega frames of 2026-09-25 with `derive_instrument_response.py`. Two weaknesses are known: the fit still holds a trace of Vega's own lines, and the bending of light by the air was not corrected first. The pipeline uses this file only until the library has its own, better measurement.
- **Blur.** Fitted to the line depths of three stars. Nothing was measured beyond the red hydrogen line, so the last value is repeated there.
- **Trail shape.** The average of 40 short Vega frames.
- **Class gap.** Made from the library's own spectra with `calibrate_class_gap_against_snr.py`. Make it again after a change to the classifier, the references or the response.

## Related pages

- [Spectroscopy pipeline](../README.md)
- [Pre-processing](../pre_processing/README.md) and [processing](../processing/README.md)
- [Scripts](../../../scripts/README.md)
