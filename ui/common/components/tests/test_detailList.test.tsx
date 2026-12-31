/**
 * @file test_detailList.test.tsx
 * @description The shared list of labels with values.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { DetailList, DetailRow } from '../DetailList';

/** The texts of the elements of one kind, in order. */
const texts = (container: HTMLElement, selector: string) =>
    Array.from(container.querySelectorAll(selector)).map((node) => node.textContent);

describe('DetailList', () => {
    it('writes each label beside its value, from items and then from rows', () => {
        const { container } = render(
            <DetailList items={[{ label: 'Exposure', value: '1 min 20 s' }]}>
                <DetailRow label="File" data-testid="file-value"><button type="button">View</button></DetailRow>
            </DetailList>,
        );
        expect(texts(container, 'dl.detail-list > dt')).toEqual(['Exposure', 'File']);
        expect(texts(container, 'dl.detail-list > dd')).toEqual(['1 min 20 s', 'View']);
        expect(screen.getByTestId('file-value').querySelector('button')).not.toBeNull();
    });

    it('reads "—" for a value that is not known, and keeps a zero', () => {
        const { container } = render(
            <DetailList items={[{ label: 'Rotation', value: null }, { label: 'Frames', value: 0 }]}>
                <DetailRow label="Stacked">{''}</DetailRow>
            </DetailList>,
        );
        expect(texts(container, 'dd')).toEqual(['—', '0', '—']);
    });

    it('gives lists under one another one label column when asked, and takes a label element', () => {
        const { container } = render(
            <DetailList aligned>
                <DetailRow label={<label htmlFor="name">Common Name</label>}><input id="name" /></DetailRow>
            </DetailList>,
        );
        expect(container.querySelector('dl')?.className).toBe('detail-list detail-list--aligned');
        expect(screen.getByLabelText('Common Name').tagName).toBe('INPUT');
    });
});
