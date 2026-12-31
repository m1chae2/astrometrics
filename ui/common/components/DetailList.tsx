/**
 * @file DetailList.tsx
 * @description A list of labels with values: each label at the left, its value beside it, in one
 * column of labels and one of values. Give the rows as `items`, or as `DetailRow` children when
 * a value holds more than text, such as a selector or a file with its buttons.
 */
import React from 'react';
import './DetailList.css';

/** What a value that is not known reads as. */
const UNKNOWN = '—';

export interface DetailRowProps {
    /** The label, such as "Plate scale": text, or a `label` element when the value is a field. */
    label: React.ReactNode;
    /** The value: text or a control. With none it reads "—". */
    children?: React.ReactNode;
    /** Names the value's cell for tests. */
    'data-testid'?: string;
}

/**
 * One label with its value. Use it inside a `DetailList`.
 */
export const DetailRow: React.FC<DetailRowProps> = ({ label, children, 'data-testid': testId }) => {
    const isUnknown = children === null || children === undefined || children === '' || typeof children === 'boolean';
    return (
        <>
            <dt>{label}</dt>
            <dd data-testid={testId}>{isUnknown ? UNKNOWN : children}</dd>
        </>
    );
};

export interface DetailItem {
    /** The label, which also tells the rows apart. */
    label: string;
    /** The value. With none it reads "—". */
    value?: React.ReactNode;
}

interface DetailListProps {
    /** Rows of plain values, listed before any children. */
    items?: readonly DetailItem[];
    /** `DetailRow` elements. */
    children?: React.ReactNode;
    /** Gives the labels a column of one width, so that lists under one another line up. */
    aligned?: boolean;
}

/**
 * A grid of labels and values, with no lines between its rows.
 */
export const DetailList: React.FC<DetailListProps> = ({ items = [], children, aligned = false }) => (
    <dl className={aligned ? 'detail-list detail-list--aligned' : 'detail-list'}>
        {items.map((item) => <DetailRow key={item.label} label={item.label}>{item.value}</DetailRow>)}
        {children}
    </dl>
);
