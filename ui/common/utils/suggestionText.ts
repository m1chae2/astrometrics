/**
 * @file suggestionText.ts
 * @description The words that say how much a suggested observation helps. The Observation Manager and
 * Image Processing both show them.
 */
import { Suggestion } from '../types/backendTypes';

/**
 * Says how much of the noise one more hour removes.
 * @param suggestion The suggestion of an observation.
 * @return One sentence, or an empty string when the gain is not known.
 */
export function suggestionGainText(suggestion: Suggestion): string {
    const gain = suggestion.noise_reduction_per_hour;
    if (gain == null) return '';
    const percent = Math.round(gain * 100);
    return `One more hour removes ${percent < 1 ? 'less than 1' : `about ${percent}`}% of the noise.`;
}
