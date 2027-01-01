import React from 'react';
import '../styles/panels.css';

export interface ControlLayoutBaseProps {
    children?: React.ReactNode;
    className?: string;
    style?: React.CSSProperties;
}

/**
 * ControlColumn Component
 * A vertical column for stacking parameter rows.
 */
export const ControlColumn: React.FC<ControlLayoutBaseProps> = ({ children, className = '', style }) => (
    <div className={`controls__column ${className}`} style={style}>
        {children}
    </div>
);

export interface ParameterRowProps extends ControlLayoutBaseProps {
    label: string;
    htmlFor?: string;
    /** Unit shown after the control, for example "s". */
    unit?: string;
    /** Puts the label above the control, for a compact group of fields side by side. */
    stacked?: boolean;
}

/**
 * ParameterRow Component
 * Renders a label on the left and a child control (input/select) on the right.
 */
export const ParameterRow: React.FC<ParameterRowProps> = ({ label, children, className = '', htmlFor, style, unit, stacked }) => (
    <div className={`parameter ${stacked ? 'parameter--stacked' : ''} ${className}`} style={style}>
        <label className="parameter__label" htmlFor={htmlFor}>{label}</label>
        {children}
        {unit && <span className="parameter__unit">{unit}</span>}
    </div>
);
