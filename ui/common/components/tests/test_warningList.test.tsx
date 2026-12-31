/**
 * @file test_warningList.test.tsx
 * @description The shared list of warnings.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { WarningList } from '../WarningList';

describe('WarningList', () => {
    it('lists each warning under the heading, with a symbol that screen readers skip', () => {
        const { container } = render(<WarningList warnings={['Stars stretched', 'Edges cut off']} />);
        expect(screen.getByText('Warnings')).toBeTruthy();
        const names = Array.from(container.querySelectorAll('li')).map((node) => node.textContent?.replace(/⚠\uFE0E/, ''));
        expect(names).toEqual(['Stars stretched', 'Edges cut off']);
        const symbols = container.querySelectorAll('.warning-list__symbol[aria-hidden="true"]');
        expect(symbols).toHaveLength(2);
    });

    it('draws nothing when nothing is wrong', () => {
        const { container } = render(<WarningList warnings={[]} />);
        expect(container.firstChild).toBeNull();
    });
});
