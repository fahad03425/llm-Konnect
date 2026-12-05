import React, { useState } from 'react';

export interface ForecastChartData {
    title?: string;
    metric?: string;
    granularity?: string;
    tier?: number;
    method?: string;
    history: { period: string; value: number }[];
    forecast: { period: string; value: number; lower: number; upper: number }[];
}

function formatCompact(val: number): string {
    const abs = Math.abs(val);
    if (abs >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`;
    if (abs >= 1_000) return `${(val / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}k`;
    return val.toFixed(0);
}

function formatFull(val: number): string {
    return val.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

export const ForecastChart: React.FC<{ data: ForecastChartData }> = ({ data }) => {
    const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

    const history = Array.isArray(data.history) ? data.history : [];
    const forecast = Array.isArray(data.forecast) ? data.forecast : [];
    const allPoints = [
        ...history.map(p => ({ ...p, isForecast: false as const, lower: p.value, upper: p.value })),
        ...forecast.map(p => ({ ...p, isForecast: true as const })),
    ];

    if (allPoints.length === 0) return null;

    const width = 640;
    const height = 220;
    const padLeft = 56;
    const padRight = 24;
    const padTop = 24;
    const padBottom = 38;
    const chartW = width - padLeft - padRight;
    const chartH = height - padTop - padBottom;

    const allVals = allPoints.flatMap(p => [p.value, p.lower, p.upper]);
    const rawMax = Math.max(...allVals, 1);
    const rawMin = Math.min(...allVals, 0);
    const yMin = Math.max(0, rawMin * 0.9);
    const yMax = rawMax * 1.12;
    const ySpan = yMax - yMin || 1;

    const xFor = (i: number) =>
        padLeft + (allPoints.length === 1 ? chartW / 2 : (i / (allPoints.length - 1)) * chartW);
    const yFor = (v: number) =>
        padTop + chartH - ((v - yMin) / ySpan) * chartH;

    const histCount = history.length;
    const histCoords = allPoints.slice(0, histCount).map((p, i) => ({ x: xFor(i), y: yFor(p.value), p }));
    const fcStartIdx = histCount > 0 ? histCount - 1 : 0;
    const fcCoords = allPoints.slice(fcStartIdx).map((p, offset) => {
        const idx = fcStartIdx + offset;
        return { x: xFor(idx), y: yFor(p.value), yLow: yFor(p.lower), yHigh: yFor(p.upper), p };
    });

    const histPath = histCoords
        .map((pt, i) => `${i === 0 ? 'M' : 'L'} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
        .join(' ');
    const histArea = histCoords.length > 1
        ? `${histPath} L ${histCoords[histCoords.length - 1].x.toFixed(1)} ${(padTop + chartH).toFixed(1)} L ${histCoords[0].x.toFixed(1)} ${(padTop + chartH).toFixed(1)} Z`
        : '';

    const fcPath = fcCoords
        .map((pt, i) => `${i === 0 ? 'M' : 'L'} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
        .join(' ');

    // Uncertainty band polygon (from last actual point through all forecast upper/lower bounds)
    const bandPoly = fcCoords.length >= 2
        ? [
            ...fcCoords.map(pt => `${pt.x.toFixed(1)},${pt.yHigh.toFixed(1)}`),
            ...[...fcCoords].reverse().map(pt => `${pt.x.toFixed(1)},${pt.yLow.toFixed(1)}`),
        ].join(' ')
        : '';

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map(t => yMin + t * ySpan);
    const maxLabels = 7;
    const step = Math.max(1, Math.ceil(allPoints.length / maxLabels));
    const hovered = hoveredIdx != null ? allPoints[hoveredIdx] : null;

    return (
        <div
            className="forecast-chart-card"
            style={{
                background: 'var(--surface, #ffffff)',
                border: '1px solid var(--border-light, #e2e8f0)',
                borderRadius: '12px',
                padding: '14px 16px',
                margin: '10px 0',
                width: '100%',
                boxSizing: 'border-box',
            }}
        >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px', marginBottom: '8px' }}>
                <div style={{ fontWeight: 700, fontSize: '0.88rem', color: 'var(--ink-primary, #111827)' }}>
                    {data.title || 'Sales Forecast'}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: '12px', fontSize: '0.74rem', color: 'var(--ink-secondary, #64748b)' }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                        <span style={{ width: 12, height: 2.5, background: '#0f9d58', display: 'inline-block', borderRadius: 2 }} />
                        Actual
                    </span>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                        <span style={{ width: 12, height: 0, borderTop: '2.5px dashed #0284c7', display: 'inline-block' }} />
                        Forecast
                    </span>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                        <span style={{ width: 10, height: 10, background: 'rgba(2, 132, 199, 0.18)', border: '1px solid rgba(2, 132, 199, 0.4)', display: 'inline-block', borderRadius: 2 }} />
                        Range
                    </span>
                </div>
            </div>

            <div style={{ position: 'relative', width: '100%' }}>
                <svg
                    viewBox={`0 0 ${width} ${height}`}
                    style={{ width: '100%', height: 'auto', display: 'block', overflow: 'visible' }}
                    onMouseLeave={() => setHoveredIdx(null)}
                >
                    <defs>
                        <linearGradient id="fcHistGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#0f9d58" stopOpacity="0.18" />
                            <stop offset="100%" stopColor="#0f9d58" stopOpacity="0.01" />
                        </linearGradient>
                    </defs>

                    {/* Horizontal grid lines & Y-axis labels */}
                    {yTicks.map((val, idx) => {
                        const y = yFor(val);
                        return (
                            <g key={idx}>
                                <line
                                    x1={padLeft}
                                    y1={y}
                                    x2={width - padRight}
                                    y2={y}
                                    stroke="var(--border-light, #e5e7eb)"
                                    strokeDasharray={idx === 0 ? undefined : '3 3'}
                                    strokeWidth="1"
                                />
                                <text
                                    x={padLeft - 8}
                                    y={y + 4}
                                    textAnchor="end"
                                    fontSize="10"
                                    fill="var(--ink-secondary, #64748b)"
                                >
                                    {formatCompact(val)}
                                </text>
                            </g>
                        );
                    })}

                    {/* Historical shaded area & line */}
                    {histArea && <path d={histArea} fill="url(#fcHistGrad)" />}
                    {histPath && (
                        <path
                            d={histPath}
                            fill="none"
                            stroke="#0f9d58"
                            strokeWidth="2.5"
                            strokeLinejoin="round"
                            strokeLinecap="round"
                        />
                    )}

                    {/* Forecast uncertainty band */}
                    {bandPoly && (
                        <polygon
                            points={bandPoly}
                            fill="rgba(2, 132, 199, 0.16)"
                            stroke="rgba(2, 132, 199, 0.35)"
                            strokeWidth="1"
                        />
                    )}

                    {/* Forecast dashed line */}
                    {fcPath && (
                        <path
                            d={fcPath}
                            fill="none"
                            stroke="#0284c7"
                            strokeWidth="2.5"
                            strokeDasharray="6 4"
                            strokeLinejoin="round"
                            strokeLinecap="round"
                        />
                    )}

                    {/* Data points + hover targets + X-axis labels */}
                    {allPoints.map((pt, i) => {
                        const x = xFor(i);
                        const y = yFor(pt.value);
                        const isHovered = hoveredIdx === i;
                        const showLabel = i % step === 0 || i === allPoints.length - 1;
                        return (
                            <g key={pt.period + i}>
                                {pt.isForecast && (
                                    <line
                                        x1={x}
                                        y1={yFor(pt.upper)}
                                        x2={x}
                                        y2={yFor(pt.lower)}
                                        stroke="#0284c7"
                                        strokeWidth="1.5"
                                        strokeOpacity="0.55"
                                    />
                                )}
                                <circle
                                    cx={x}
                                    cy={y}
                                    r={isHovered ? 5.5 : pt.isForecast ? 4.5 : 3}
                                    fill={pt.isForecast ? '#0284c7' : '#0f9d58'}
                                    stroke="#ffffff"
                                    strokeWidth="1.5"
                                />
                                {showLabel && (
                                    <text
                                        x={x}
                                        y={height - 12}
                                        textAnchor="middle"
                                        fontSize="10"
                                        fontWeight={pt.isForecast ? 700 : 400}
                                        fill={pt.isForecast ? '#0284c7' : 'var(--ink-secondary, #64748b)'}
                                    >
                                        {pt.period}
                                    </text>
                                )}
                                <rect
                                    x={x - 14}
                                    y={padTop}
                                    width={28}
                                    height={chartH}
                                    fill="transparent"
                                    style={{ cursor: 'pointer' }}
                                    onMouseEnter={() => setHoveredIdx(i)}
                                />
                            </g>
                        );
                    })}
                </svg>

                {hovered && (
                    <div
                        style={{
                            marginTop: '6px',
                            padding: '6px 10px',
                            borderRadius: '8px',
                            background: 'var(--surface-subtle, #f8fafc)',
                            border: '1px solid var(--border-light, #e2e8f0)',
                            fontSize: '0.78rem',
                            color: 'var(--ink-primary, #111827)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: '12px',
                        }}
                    >
                        <strong>{hovered.period}</strong>
                        {hovered.isForecast ? (
                            <span>
                                Forecast: <strong style={{ color: '#0284c7' }}>{formatFull(hovered.value)}</strong>{' '}
                                <span style={{ color: 'var(--ink-secondary, #64748b)' }}>
                                    (Range: {formatFull(hovered.lower)} – {formatFull(hovered.upper)})
                                </span>
                            </span>
                        ) : (
                            <span>
                                Actual: <strong style={{ color: '#0f9d58' }}>{formatFull(hovered.value)}</strong>
                            </span>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
};
