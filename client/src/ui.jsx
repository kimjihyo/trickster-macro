import React from "react";

export function Card({ title, children }) {
  return (
    <section className="card">
      {title && <div className="card-title">{title}</div>}
      {children}
    </section>
  );
}

export function Row({ label, sub, children }) {
  return (
    <div className="row">
      <div className="label">
        {label}
        {sub && <small>{sub}</small>}
      </div>
      {children}
    </div>
  );
}

export function Value({ children, muted }) {
  return <span className={muted ? "value muted" : "value"}>{children}</span>;
}

export function Switch({ checked, onChange, disabled, label }) {
  return (
    <button
      className="switch"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
    />
  );
}

export function Stepper({ value, min, max, step, unit = "", onChange, disabled }) {
  const set = (next) => onChange(Math.max(min, Math.min(max, next)));
  return (
    <div className="stepper">
      <button aria-label="줄이기" disabled={disabled || value <= min} onClick={() => set(value - step)}>
        −
      </button>
      <span className="amount">
        {value}
        {unit}
      </span>
      <button aria-label="늘리기" disabled={disabled || value >= max} onClick={() => set(value + step)}>
        +
      </button>
    </div>
  );
}

export function Gauge({ value, max, color }) {
  const ratio = max ? Math.max(0, Math.min(1, value / max)) : 0;
  return (
    <div className="bar">
      <i style={{ width: `${ratio * 100}%`, background: color }} />
    </div>
  );
}

export function Meter({ label, value, max, color }) {
  return (
    <div className="meter">
      <div className="meter-head">
        <span>{label}</span>
        <span className="meter-value">
          {number(value)} / {number(max)}
        </span>
      </div>
      <Gauge value={value} max={max} color={color} />
    </div>
  );
}

export const number = (n) => (n === null || n === undefined ? "—" : Number(n).toLocaleString("ko-KR"));
