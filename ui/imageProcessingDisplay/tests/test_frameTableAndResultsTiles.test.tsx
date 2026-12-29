/**
 * @fileoverview Tests that the file browser shows only numbers the backend sends: no star width column that
 * nothing fills.
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { FileBrowser } from '../fileBrowser/FileBrowser';

describe('FileBrowser', () => {
    it('has no star width column', () => {
        render(
            <FileBrowser
                files={[]}
                rejectedFiles={[]}
                onSelectFile={() => {}}
                selectedFile={null}
                searchTerm=""
                onSearchChange={() => {}}
                checkedFiles={new Set()}
                onToggleFile={() => {}}
                onToggleAll={() => {}}
                selectedCamera=""
            />
        );
        expect(screen.queryByText('FWHM')).toBeNull();
        expect(screen.getByText('Status')).toBeTruthy();
    });

    /** A frame the variable-star search left out reads "Unusual brightness" and says it is still stacked. */
    it('labels a left-out frame as unusual brightness, not rejected', () => {
        const file = {
            path: '/lib/M_31_Light_Luminance_119.fits',
            name: 'M_31_Light_Luminance_119.fits',
            camera: 'ZWO ASI 533MM Pro',
            gain: null,
            exposure_s: 60,
            filter: 'L',
            date: '2026-11-04 21:09:58',
        };
        render(
            <FileBrowser
                files={[file]}
                rejectedFiles={[file.path]}
                onSelectFile={() => {}}
                selectedFile={null}
                searchTerm=""
                onSearchChange={() => {}}
                checkedFiles={new Set()}
                onToggleFile={() => {}}
                onToggleAll={() => {}}
                selectedCamera="All"
            />
        );
        expect(screen.getByText('Unusual brightness')).toBeTruthy();
        expect(screen.queryByText('Rejected')).toBeNull();
    });
});
