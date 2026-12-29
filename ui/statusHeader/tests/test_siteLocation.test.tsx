/**
 * @file test_siteLocation.test.tsx
 * @description Tests of the location fields of Settings: what is accepted, how an old longitude shows, and
 * that a session turns them off. Every site here is made up.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ObservatoryForm } from '../settings/components/ObservatoryForm';
import { shownSiteValue, siteErrors } from '../settings/utils/siteLocation';

const app = vi.hoisted(() => ({ session: null as { controls_locked: boolean } | null }));
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => ({ session: app.session }) }));
vi.mock('../settings/components/ObservatorySourceControl', () => ({ ObservatorySourceControl: () => null }));
vi.mock('../settings/components/UseCurrentLocation', () => ({ UseCurrentLocation: () => null }));

const at = (values: Record<string, string>) => ({ 'Observatory.Location': values });
/** The errors after the user typed these values over an empty site. */
const typed = (values: Record<string, string>) => siteErrors(at(values), at(values));

describe('siteErrors', () => {
    it.each([
        { latitude: '10.5', longitude: '-20', elevation: '' },
        { latitude: '-90', longitude: '180', elevation: '-5' },
        { latitude: '', longitude: '', elevation: '' },
    ])('accepts %o', (values) => {
        expect(typed(values)).toEqual({});
    });

    it('marks what is out of range, not a number, or set alone', () => {
        expect(Object.keys(typed({ latitude: '91', longitude: '181', elevation: 'high' }))).toEqual(
            ['latitude', 'longitude', 'elevation']
        );
        expect(typed({ latitude: '10', longitude: '' })).toEqual({ longitude: 'Required' });
        expect(typed({ latitude: '', longitude: '20' })).toEqual({ latitude: 'Required' });
    });

    it('does not judge what was not touched', () => {
        expect(siteErrors(at({ latitude: '10', longitude: '250' }), {})).toEqual({});
    });
});

describe('shownSiteValue', () => {
    it('shows an old longitude above 180 counted westward, and every other value as stored', () => {
        const data = at({ latitude: '10.123456', longitude: '250.10' });
        expect(shownSiteValue(data, {}, 'longitude')).toBe('-109.90');
        expect(shownSiteValue(data, {}, 'latitude')).toBe('10.123456');
        // What the user types is shown as typed.
        expect(shownSiteValue(data, data, 'longitude')).toBe('250.10');
    });
});

describe('ObservatoryForm location', () => {
    const draw = () => render(
        <ObservatoryForm
            configData={at({ latitude: '10.5', longitude: '-20.25', elevation: '30' })}
            handleConfigChange={vi.fn()}
            controllerModeEnabled={false}
            isChangingControlMode={false}
            onSetControlMode={vi.fn()}
        />
    );

    it('shows the three values', () => {
        app.session = null;
        draw();
        expect(screen.getByRole('textbox', { name: 'Latitude (°)' })).toHaveValue('10.5');
        expect(screen.getByRole('textbox', { name: 'Longitude (°)' })).toHaveValue('-20.25');
        expect(screen.getByRole('textbox', { name: 'Elevation (m)' })).toHaveValue('30');
    });

    it('turns them off while a session runs or is paused', () => {
        app.session = { controls_locked: true };
        draw();
        for (const name of ['Latitude (°)', 'Longitude (°)', 'Elevation (m)']) {
            expect(screen.getByRole('textbox', { name })).toBeDisabled();
        }
    });
});
