"""
Module 6.8 (Verified Report Generator) — charts.py

Deterministic, publication-quality static chart generation using Matplotlib (Agg backend).
Matches executive pharmacy performance report aesthetics:
- Figure 1: Monthly Revenue (2024 vs 2025 / Historical Trend)
- Figure 2: Total Revenue by Branch (Horizontal Bar)
- Figure 3: Revenue Share by Client Type (Donut Chart - strictly circular)
- Figure 4: Top 12 Products by Revenue (Horizontal Teal Bar)
- Figure 5: 10 Slowest-Moving Products by Revenue (Horizontal Coral Bar)
- Figure 6: Number of Transactions by Hour of Day (Peak Hours Highlighted)
- Figure 7: Revenue by Day of Week (Bar Chart)
- Figure 8: Cashier Performance — Revenue Processed (Horizontal Navy Bar)
- Figure 9: Top 10 Customers by Outstanding Balance (Horizontal Orange Bar)
- Figure 10: Stock Expiry Risk by Time Window (if expiry metrics present)
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")  # Non-interactive backend
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker

from app.core.config import settings
from app.reporting.models import ReportData

# ══════════════════════════════════════════════════════════════════════════════
# Crisp, Publication-Ready Typography & Layout Styles
# ══════════════════════════════════════════════════════════════════════════════
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["Segoe UI", "Arial", "DejaVu Sans", "Helvetica", "sans-serif"]
plt.rcParams["font.size"] = 9.0
plt.rcParams["axes.titlesize"] = 11.0
plt.rcParams["axes.titleweight"] = "bold"
plt.rcParams["axes.titlepad"] = 12
plt.rcParams["axes.labelsize"] = 8.5
plt.rcParams["axes.labelweight"] = "normal"
plt.rcParams["axes.edgecolor"] = "#cbd5e1"
plt.rcParams["axes.linewidth"] = 0.8
plt.rcParams["text.color"] = "#0f172a"
plt.rcParams["axes.labelcolor"] = "#475569"
plt.rcParams["xtick.color"] = "#475569"
plt.rcParams["ytick.color"] = "#475569"
plt.rcParams["xtick.labelsize"] = 8.0
plt.rcParams["ytick.labelsize"] = 8.0
plt.rcParams["figure.autolayout"] = False


def _format_rupee_axis(x, pos=None):
    """Format large numbers for axis labels (e.g. 500k, 1.5M, 20.0M)."""
    if abs(x) >= 1_000_000:
        return f"{x*1e-6:.1f}M" if (x % 1_000_000 != 0) else f"{x*1e-6:.0f}M"
    if abs(x) >= 1_000:
        return f"{x*1e-3:.0f}k"
    return f"{x:.0f}"


def render_monthly_revenue_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 1: Monthly Revenue (2024 vs 2025 or timeline)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    trend_data = report_data.monthly_trend
    if not trend_data:
        rev_trend = report_data.get_kpi("revenue_trend")
        if rev_trend and getattr(rev_trend, "series", None):
            trend_data = rev_trend.series

    if not trend_data:
        return None

    fig, ax = plt.subplots(figsize=(7.0, 2.8), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    has_years = any("year" in pt for pt in trend_data)
    months_order = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    if has_years:
        years = sorted({str(pt.get("year")) for pt in trend_data if pt.get("year") is not None})[-5:]
        palette = ["#1e3a5f", "#0d7377", "#d97706", "#7c3aed", "#ea580c"]
        for year_idx, year in enumerate(years):
            year_rows = [pt for pt in trend_data if str(pt.get("year")) == year]
            points = sorted(
                ((int(pt.get("month_num", 1)) - 1, float(pt.get("revenue") or 0.0)) for pt in year_rows),
                key=lambda item: item[0],
            )
            if not points:
                continue
            xs, ys = zip(*points)
            ax.plot(xs, ys, marker="o", markersize=5, color=palette[year_idx % len(palette)], linewidth=2.2, label=year)
            if len(years) == 1:
                ax.fill_between(xs, ys, color=palette[year_idx % len(palette)], alpha=0.10)
        ax.set_xticks(range(12))
        ax.set_xticklabels(months_order, fontsize=8.0, color="#334155")
    else:
        labels = [str(pt.get("period") or f"P{i+1}") for i, pt in enumerate(trend_data[:12])]
        values = [float(pt.get("revenue") or pt.get("value") or 0.0) for pt in trend_data[:12]]
        ax.plot(range(len(labels)), values, marker="o", markersize=4.2, color="#1e3a5f", linewidth=1.8, label="Monthly Revenue")
        ax.fill_between(range(len(labels)), values, color="#1e3a5f", alpha=0.05)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=30, ha="right", fontsize=8.0, color="#334155")

    ax.yaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_ylabel(f"Revenue ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Monthly sales trend", fontsize=13.0, fontweight="bold", color="#0f172a", pad=12)

    handles, _ = ax.get_legend_handles_labels()
    if handles:
        ax.legend(loc="upper right", frameon=True, facecolor="#ffffff", edgecolor="#e2e8f0", fontsize=8.0)
    ax.tick_params(axis="both", labelsize=8.0, colors="#334155")
    ax.set_ylim(bottom=0)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_branch_performance_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 2: Total Revenue by Branch (Horizontal Bar Chart)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    branches = report_data.branch_performance
    if not branches:
        return None

    names = [str(b.get("branch", "Branch")) for b in branches]
    values = [float(b.get("revenue", 0.0)) for b in branches]
    avg_bills = [float(b.get("avg_bill", 0.0)) for b in branches]

    names.reverse()
    values.reverse()
    avg_bills.reverse()

    colors = ["#1e3a5f", "#0d7377", "#d97706"]
    bar_colors = [colors[i % len(colors)] for i in range(len(names))]

    fig, ax = plt.subplots(figsize=(7.0, 2.3), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(names, values, color=bar_colors, height=0.52, edgecolor="none")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Revenue ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Revenue by branch / store", fontsize=13.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=8.0, colors="#334155")

    for bar, val, bill in zip(bars, values, avg_bills):
        w = bar.get_width()
        bill_str = f" (Avg: {bill:,.0f})" if bill > 0 else ""
        val_lbl = f"{curr} {val*1e-6:.2f}M" if val >= 1e6 else f"{curr} {val:,.0f}"
        ax.text(w * 1.01, bar.get_y() + bar.get_height()/2, f" {val_lbl}{bill_str}",
                va="center", ha="left", fontsize=7.6, fontweight="600", color="#1e293b")

    if values:
        ax.set_xlim(0, max(values) * 1.35)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_payment_mix_donut(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 3: Revenue Share by Client Type (Strictly Circular Donut Chart)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    mix = report_data.payment_mix
    if not mix:
        return None

    pairs = [
        (str(m.get("client_type") or m.get("payment_method") or m.get("name") or "Other"), float(m.get("revenue") or m.get("amount") or 0.0))
        for m in mix
    ]
    pairs = [(lbl, val) for lbl, val in pairs if math.isfinite(val) and val > 0]
    if not pairs:
        return None
    labels = [p[0] for p in pairs]
    values = [p[1] for p in pairs]
    total_val = sum(values) if sum(values) > 0 else 1.0
    colors = ["#1e3a5f", "#0d7377", "#d97706", "#f97316", "#64748b", "#6366f1", "#10b981"]

    fig, ax = plt.subplots(figsize=(6.4, 3.2), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    ax.axis("equal")  # Strict 1:1 circle, preventing any oval squishing!

    wedges, texts, autotexts = ax.pie(
        values,
        labels=None,
        autopct="%1.1f%%",
        pctdistance=0.76,
        startangle=140,
        colors=colors[:len(values)],
        wedgeprops=dict(width=0.38, edgecolor="#ffffff", linewidth=2),
    )

    for at in autotexts:
        at.set_color("#ffffff")
        at.set_fontsize(8.0)
        at.set_fontweight("bold")

    tot_str = f"{curr} {total_val*1e-6:.1f}M" if total_val >= 1e6 else f"{curr} {total_val:,.0f}"
    ax.text(0, 0, f"Total Sales\n{tot_str}", ha="center", va="center", fontsize=8.8, fontweight="bold", color="#0f172a")

    legend_labels = []
    for l, v in zip(labels, values):
        pct = (v / total_val) * 100.0
        v_str = f"{curr} {v*1e-6:.1f}M" if v >= 1e6 else (f"{curr} {v*1e-3:.0f}k" if v >= 1000 else f"{curr} {v:,.0f}")
        legend_labels.append(f"{l}: {pct:.1f}% ({v_str})")

    ax.legend(wedges, legend_labels, loc="center left", bbox_to_anchor=(0.95, 0.5), frameon=True, facecolor="#f8fafc", edgecolor="#e2e8f0", fontsize=8.0)
    ax.set_title("Revenue Share by Payment Channel", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_top_products_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 4: Top 12 Products by Revenue (Horizontal Teal Bar)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    products = report_data.top_products[:12]
    if not products:
        cat_kpi = report_data.get_kpi("revenue_breakdown_by_category") or report_data.get_kpi("top_products_ecom")
        if cat_kpi and getattr(cat_kpi, "breakdown", None):
            products = [{"name": b.get("name") or b.get("category") or "Product", "amount": b.get("amount") or b.get("revenue") or 0.0} for b in cat_kpi.breakdown]
    if not products:
        return None

    names = [str(p.get("name", "Product")) for p in products]
    values = [float(p.get("amount", 0.0)) for p in products]

    names.reverse()
    values.reverse()

    fig, ax = plt.subplots(figsize=(7.0, 3.6), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(names, values, color="#0d7377", height=0.58, edgecolor="none")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Revenue ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Top 12 Products by Revenue", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=7.8, colors="#334155")

    for bar in bars:
        w = bar.get_width()
        lbl = f" {_format_rupee_axis(w)}"
        ax.text(w * 1.01, bar.get_y() + bar.get_height()/2, lbl, va="center", ha="left", fontsize=7.5, color="#0f172a")

    if values:
        ax.set_xlim(0, max(values) * 1.20)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_slow_products_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 5: 10 Slowest-Moving Products by Revenue (Horizontal Coral Bar)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    products = report_data.slow_products[:10]
    if not products:
        return None

    names = [str(p.get("name", "Product")) for p in products]
    values = [float(p.get("amount", 0.0)) for p in products]

    names.reverse()
    values.reverse()

    fig, ax = plt.subplots(figsize=(7.0, 3.1), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(names, values, color="#ea580c", height=0.58, edgecolor="none")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Revenue ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("10 Slowest-Moving Products by Revenue", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=7.8, colors="#334155")

    for bar in bars:
        w = bar.get_width()
        lbl = f" {_format_rupee_axis(w)}"
        ax.text(w * 1.01, bar.get_y() + bar.get_height()/2, lbl, va="center", ha="left", fontsize=7.5, color="#0f172a")

    if values:
        ax.set_xlim(0, max(values) * 1.22)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_hourly_traffic_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 6: Number of Transactions by Hour of Day (Peak hours highlighted)."""
    traffic = report_data.hourly_traffic
    if not traffic:
        return None

    hours = [int(t.get("hour", 0)) for t in traffic]
    counts = [int(t.get("count", 0)) for t in traffic]
    labels = [f"{h:02d}:00" for h in hours]

    peak_idx = max(range(len(counts)), key=counts.__getitem__)
    colors = ["#d97706" if idx == peak_idx else "#1e3a5f" for idx in range(len(hours))]

    fig, ax = plt.subplots(figsize=(7.0, 2.6), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    ax.bar(range(len(labels)), counts, color=colors, width=0.68, edgecolor="none")
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=7.8, color="#334155")
    ax.set_ylabel("Number of Orders / Bills", fontsize=8.2, color="#475569")
    ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title(f"Transactions by hour (busiest: {hours[peak_idx]:02d}:00)", fontsize=12.5, fontweight="bold", color="#0f172a", pad=12)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_daily_traffic_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 7: Revenue by Day of Week."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    traffic = report_data.daily_traffic
    if not traffic:
        return None

    days = [str(t.get("day", "Day")) for t in traffic]
    revenues = [float(t.get("revenue", 0.0)) for t in traffic]

    fig, ax = plt.subplots(figsize=(7.0, 2.4), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    ax.bar(days, revenues, color="#0d7377", width=0.55, edgecolor="none")
    ax.yaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_ylabel(f"Revenue ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Revenue by Day of Week", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=8.0, colors="#334155")

    # Add daily average benchmark line
    if revenues:
        avg_rev = sum(revenues) / len(revenues)
        ax.axhline(avg_rev, color="#d97706", linestyle=":", linewidth=1.2, label=f"Avg Daily: {_format_rupee_axis(avg_rev)}")
        ax.legend(loc="upper right", frameon=True, facecolor="#ffffff", edgecolor="#e2e8f0", fontsize=7.8)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_cashier_performance_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 8: Cashier Performance — Revenue Processed (Horizontal Navy Bar)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    cashiers = report_data.cashier_performance
    if not cashiers:
        return None

    names = [str(c.get("cashier", "Cashier")) for c in cashiers]
    revenues = [float(c.get("revenue", 0.0)) for c in cashiers]
    bills = [int(c.get("invoices", 0)) for c in cashiers]

    names.reverse()
    revenues.reverse()
    bills.reverse()

    fig, ax = plt.subplots(figsize=(7.0, 2.6), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(names, revenues, color="#1e3a5f", height=0.55, edgecolor="none")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Revenue Processed ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Cashier Performance — Total Revenue Processed", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=8.0, colors="#334155")

    for bar, rev, b_cnt in zip(bars, revenues, bills):
        w = bar.get_width()
        b_str = f" ({b_cnt} bills)" if b_cnt > 0 else ""
        val_lbl = f"{curr} {rev*1e-6:.2f}M" if rev >= 1e6 else f"{curr} {rev:,.0f}"
        ax.text(w * 1.01, bar.get_y() + bar.get_height()/2, f" {val_lbl}{b_str}",
                va="center", ha="left", fontsize=7.6, color="#0f172a")

    if revenues:
        ax.set_xlim(0, max(revenues) * 1.35)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_top_debtors_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 9: Top 10 Customers by Outstanding Balance (Horizontal Orange Bar)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    debtors = report_data.top_debtors[:10]
    if not debtors:
        return None

    names = [str(d.get("customer", "Customer")) for d in debtors]
    balances = [float(d.get("balance", 0.0)) for d in debtors]

    names.reverse()
    balances.reverse()

    fig, ax = plt.subplots(figsize=(7.0, 3.1), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(names, balances, color="#ea580c", height=0.58, edgecolor="none")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Outstanding Balance ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Top 10 Customers by Outstanding Balance", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    ax.tick_params(axis="both", labelsize=7.8, colors="#334155")

    for bar in bars:
        w = bar.get_width()
        ax.text(w * 1.01, bar.get_y() + bar.get_height()/2, f" {curr} {w:,.0f}", va="center", ha="left", fontsize=7.5, color="#0f172a")

    if balances:
        ax.set_xlim(0, max(balances) * 1.25)

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_expiry_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 10: Stock Expiry Risk."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    near_kpi = report_data.get_kpi("expiring_value_30d") or report_data.get_kpi("near_expiry_total")
    exp_kpi = report_data.get_kpi("expired_stock_value")
    if not near_kpi and not exp_kpi:
        return None
    labels = []
    values = []
    if near_kpi and near_kpi.value is not None:
        labels.append("Near Expiry (<30d)")
        values.append(float(near_kpi.value))
    if exp_kpi and exp_kpi.value is not None:
        labels.append("Expired Stock")
        values.append(float(exp_kpi.value))
    if not values or sum(values) == 0:
        return None

    fig, ax = plt.subplots(figsize=(6.5, 2.8), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    colors = ["#f59e0b", "#ef4444"]
    bars = ax.bar(labels, values, color=colors[:len(labels)], width=0.4)
    ax.yaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_ylabel(f"Value ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Stock Expiry Exposure", fontsize=10.5, fontweight="bold", color="#0f172a", pad=10)
    for bar in bars:
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width()/2, h * 1.01, f" {_format_rupee_axis(h)}", ha="center", va="bottom", fontsize=7.8, color="#0f172a")
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_supplier_payables_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 11: Top Suppliers by Amount Owed (Payables)."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    payables = report_data.supplier_payables
    if not payables:
        sp_kpi = report_data.get_kpi("supplier_payable_by_supplier")
        if sp_kpi and getattr(sp_kpi, "breakdown", None):
            payables = list(sp_kpi.breakdown)
    if not payables:
        return None

    items = []
    for sp in payables:
        s_name = str(sp.get("supplier_name") or sp.get("supplier") or sp.get("supplier_id") or "Supplier")
        if len(s_name) > 26:
            s_name = s_name[:23] + "..."
        amt = float(sp.get("total_payable") or sp.get("payable_amount") or sp.get("amount") or 0.0)
        due = sp.get("earliest_due_date") or sp.get("due_date")
        if amt > 0:
            items.append((s_name, amt, str(due) if due else None))

    if not items:
        return None

    items.sort(key=lambda x: x[1], reverse=True)
    top_items = items[:8]
    top_items.reverse()

    suppliers = [it[0] for it in top_items]
    amounts = [it[1] for it in top_items]

    fig, ax = plt.subplots(figsize=(6.8, max(2.6, len(suppliers) * 0.38 + 0.8)), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(suppliers, amounts, color="#0284c7", height=0.55)
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Outstanding Balance ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Supplier Credit & Payables by Distributor", fontsize=10.5, fontweight="bold", color="#0f172a", pad=10)

    for bar, item in zip(bars, top_items):
        w = bar.get_width()
        due_lbl = f" (Due {item[2]})" if item[2] else ""
        ax.text(w * 1.01, bar.get_y() + bar.get_height() / 2, f" {_format_rupee_axis(w)}{due_lbl}", ha="left", va="center", fontsize=7.6, color="#0f172a")

    if amounts:
        ax.set_xlim(0, max(amounts) * 1.30)

    try:
        plt.tight_layout()
    except Exception:
        pass
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_dead_stock_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 12: Top Items by Tied-Up Dead Stock Value."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    dead_items = report_data.dead_stock_items
    if not dead_items:
        ds_kpi = report_data.get_kpi("dead_stock_value")
        if ds_kpi and getattr(ds_kpi, "breakdown", None):
            dead_items = list(ds_kpi.breakdown)
    if not dead_items:
        return None

    items = []
    for ds in dead_items:
        p_name = str(ds.get("product_name") or ds.get("name") or ds.get("product_id") or "Product")
        if len(p_name) > 26:
            p_name = p_name[:23] + "..."
        val = float(ds.get("tied_up_value") or ds.get("dead_stock_value") or ds.get("value") or ds.get("line_value") or ds.get("stock_value") or ds.get("amount") or 0.0)
        if val > 0:
            items.append((p_name, val))

    if not items:
        return None

    items.sort(key=lambda x: x[1], reverse=True)
    top_items = items[:8]
    top_items.reverse()

    products = [it[0] for it in top_items]
    values = [it[1] for it in top_items]

    fig, ax = plt.subplots(figsize=(6.8, max(2.6, len(products) * 0.38 + 0.8)), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    bars = ax.barh(products, values, color="#e11d48", height=0.55)
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Tied-Up Value ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Dead Stock: Top Dormant Inventory Capital", fontsize=10.5, fontweight="bold", color="#0f172a", pad=10)

    for bar in bars:
        w = bar.get_width()
        ax.text(w * 1.01, bar.get_y() + bar.get_height() / 2, f" {_format_rupee_axis(w)}", ha="left", va="center", fontsize=7.6, color="#0f172a")

    if values:
        ax.set_xlim(0, max(values) * 1.25)

    try:
        plt.tight_layout()
    except Exception:
        pass
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_category_margin_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Figure 13: Gross Profit Margin by Product Category."""
    margins = report_data.category_margins
    if not margins:
        cm_kpi = report_data.get_kpi("gross_margin_by_category")
        if cm_kpi and getattr(cm_kpi, "breakdown", None):
            margins = list(cm_kpi.breakdown)
    if not margins:
        return None

    is_share_only = all(
        bool(cm.get("is_revenue_share")) or (cm.get("margin_pct") is None and cm.get("gross_margin_pct") is None and cm.get("margin") is None)
        for cm in margins
    )
    items = []
    for cm in margins:
        c_name = str(cm.get("category") or cm.get("name") or "Category")
        if len(c_name) > 26:
            c_name = c_name[:23] + "..."
        raw_val = cm.get("share_pct") if is_share_only else (cm.get("margin_pct") or cm.get("gross_margin_pct") or cm.get("margin") or 0.0)
        m_pct = float(raw_val or 0.0)
        if not math.isfinite(m_pct):
            m_pct = 0.0
        items.append((c_name, m_pct))

    if not items:
        return None

    items.sort(key=lambda x: x[1], reverse=True)
    top_items = items[:8]
    top_items.reverse()

    categories = [it[0] for it in top_items]
    pcts = [it[1] for it in top_items]

    fig, ax = plt.subplots(figsize=(6.8, max(2.6, len(categories) * 0.38 + 0.8)), dpi=200)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")

    min_p = min(pcts) if pcts else 0.0
    max_p = max(pcts) if pcts else 20.0
    lo_x = min(0.0, min_p * 1.15)
    hi_x = max(max_p * 1.25, 20.0)
    if hi_x - lo_x < 1.0:
        hi_x = lo_x + 20.0
    ax.set_xlim(lo_x, hi_x)

    bars = ax.barh(categories, pcts, color="#0d7377" if is_share_only else "#059669", height=0.55)
    ax.set_xlabel("Revenue Share (%)" if is_share_only else "Gross Margin (%)", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Revenue Share by Category" if is_share_only else "Gross Margin by Category", fontsize=10.5, fontweight="bold", color="#0f172a", pad=10)

    span_x = hi_x - lo_x
    for bar in bars:
        w = bar.get_width()
        tx = min(hi_x - span_x * 0.02, max(lo_x + span_x * 0.02, w + span_x * 0.015 if w >= 0 else w - span_x * 0.015))
        ax.text(tx, bar.get_y() + bar.get_height() / 2, f" {w:.1f}%", ha="left" if w >= 0 else "right", va="center", fontsize=7.6, color="#0f172a", clip_on=True)

    try:
        plt.tight_layout()
    except Exception:
        pass
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_period_comparison_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Compare only measured current/prior period KPIs, with a separate scale per metric."""
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    labels = {
        "total_revenue": ("Sales revenue", curr),
        "gmv": ("Gross Merchandise Value", curr),
        "ecommerce_net_sales": ("Net Sales", curr),
        "transaction_count": ("Transactions", "count"),
        "total_orders": ("Orders", "count"),
        "average_transaction_value": ("Average bill", curr),
        "average_order_value_ecom": ("Average Order Value", curr),
        "gross_profit": ("Gross profit", curr),
        "ecom_gross_profit": ("Gross Profit", curr),
    }
    available = []
    for key, (label, unit) in labels.items():
        row = report_data.period_comparison.get(key, {})
        if isinstance(row, dict) and row.get("current") is not None and row.get("previous") is not None:
            available.append((label, unit, float(row["previous"]), float(row["current"])))
    if not available:
        return None

    fig, axes = plt.subplots(1, len(available), figsize=(max(5.4, 3.0 * len(available)), 3.0), squeeze=False, dpi=250)
    fig.patch.set_facecolor("#ffffff")
    colors = ["#94a3b8", "#0d7377"]
    for ax, (label, unit, previous, current) in zip(axes[0], available):
        ax.set_facecolor("#ffffff")
        bars = ax.bar(["Previous", "Current"], [previous, current], color=colors, width=0.58)
        ax.set_title(label, fontsize=11, weight="bold", color="#0f172a", pad=10)
        ax.grid(True, axis="y", linestyle="--", alpha=0.35, color="#cbd5e1")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", left=False, labelleft=False)
        ax.tick_params(axis="x", labelsize=9)
        max_abs = max(abs(previous), abs(current), 1.0)
        ax.set_ylim(min(0, min(previous, current) * 1.25), max(0, max(previous, current) * 1.3))
        for bar, value in zip(bars, (previous, current)):
            text = f"{unit} {value:,.0f}" if unit != "count" else f"{value:,.0f}"
            offset = max_abs * 0.04
            ax.text(bar.get_x() + bar.get_width() / 2, value + (offset if value >= 0 else -offset), text,
                    ha="center", va="bottom" if value >= 0 else "top", fontsize=8, color="#334155", weight="bold")
    fig.suptitle("Current period compared with previous period", fontsize=14, weight="bold", color="#0f172a", y=1.03)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_revenue_waterfall_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """E-Commerce Gross-to-Net Revenue & Margin Waterfall."""
    wf = getattr(report_data, "ecommerce_waterfall", None) or {}
    if not wf or not wf.get("gmv"):
        return None
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "USD"
    stages = ["GMV", "Discounts", "Refunds", "Net Sales"]
    values = [float(wf["gmv"]), -float(wf.get("discounts") or 0.0), -float(wf.get("refunds") or 0.0), float(wf["net_sales"])]
    bar_colors = ["#1e3a5f", "#f59e0b", "#ef4444", "#0d7377"]
    if wf.get("gross_profit") is not None:
        stages.append("Gross Profit")
        values.append(float(wf["gross_profit"]))
        bar_colors.append("#059669")

    fig, ax = plt.subplots(figsize=(7.0, 2.8), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    bars = ax.bar(stages, [abs(v) for v in values], color=bar_colors, width=0.52)
    ax.yaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_ylabel(f"Amount ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Gross-to-Net Revenue & Profitability Bridge", fontsize=11.0, fontweight="bold", color="#0f172a", pad=12)
    max_v = max([abs(v) for v in values] or [1.0])
    ax.set_ylim(0, max_v * 1.24)
    for bar, raw_v in zip(bars, values):
        h = bar.get_height()
        prefix = "-" if raw_v < 0 else ""
        ax.text(bar.get_x() + bar.get_width() / 2, h + max_v * 0.02, f"{prefix}{curr} {_format_rupee_axis(h)}",
                ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#0f172a")
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_refund_offenders_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Top Refunded SKUs by Refund Value."""
    offenders = getattr(report_data, "refund_offenders", None) or []
    if not offenders:
        return None
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "USD"
    top = offenders[:8]
    names = [str(r.get("product") or "SKU")[:26] for r in reversed(top)]
    vals = [float(r.get("refund_amount") or 0.0) for r in reversed(top)]
    rates = [float(r.get("refund_rate_pct") or 0.0) for r in reversed(top)]

    fig, ax = plt.subplots(figsize=(7.0, max(2.6, len(names) * 0.38 + 0.8)), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    bars = ax.barh(names, vals, color="#dc2626", height=0.55)
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_xlabel(f"Refunded Value ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="x", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Top Refunded SKUs & Return Rates", fontsize=11.0, fontweight="bold", color="#0f172a", pad=10)
    for bar, rate in zip(bars, rates):
        w = bar.get_width()
        ax.text(w * 1.01, bar.get_y() + bar.get_height() / 2, f" {curr} {_format_rupee_axis(w)} ({rate:.1f}%)",
                va="center", ha="left", fontsize=7.5, color="#0f172a")
    if vals:
        ax.set_xlim(0, max(vals) * 1.35)
    try:
        plt.tight_layout()
    except Exception:
        pass
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_expiry_buckets_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Pharmacy 30/60/90-Day + Expired Stock Risk Buckets."""
    eb = getattr(report_data, "expiry_buckets", None) or {}
    if not eb:
        return None
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    pairs = [
        ("Expired", float(eb.get("expired") or 0.0), "#dc2626"),
        ("0–30 Days", float(eb.get("days_0_30") or 0.0), "#ea580c"),
        ("31–60 Days", float(eb.get("days_31_60") or 0.0), "#f59e0b"),
        ("61–90 Days", float(eb.get("days_61_90") or 0.0), "#0284c7"),
    ]
    if sum(p[1] for p in pairs) <= 0:
        return None

    labels = [p[0] for p in pairs]
    vals = [p[1] for p in pairs]
    bar_colors = [p[2] for p in pairs]

    fig, ax = plt.subplots(figsize=(6.8, 2.7), dpi=250)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    bars = ax.bar(labels, vals, color=bar_colors, width=0.5)
    ax.yaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax.set_ylabel(f"Capital at Risk ({curr})", fontsize=8.2, color="#475569")
    ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#e2e8f0")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Pharmacy Stock Expiry Exposure by Maturity Bucket", fontsize=11.0, fontweight="bold", color="#0f172a", pad=10)
    max_v = max(vals) or 1.0
    ax.set_ylim(0, max_v * 1.24)
    for bar in bars:
        h = bar.get_height()
        if h > 0:
            ax.text(bar.get_x() + bar.get_width() / 2, h + max_v * 0.02, f"{curr} {_format_rupee_axis(h)}",
                    ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#0f172a")
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=250, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_category_margin_vs_revenue_chart(report_data: ReportData, out_path: Path) -> Optional[Path]:
    """Dual-Panel Category Revenue vs. Gross Margin % Chart."""
    margins = report_data.category_margins
    if not margins:
        return None
    curr = report_data.get_currency() if hasattr(report_data, "get_currency") else "PKR"
    is_share_only = all(
        bool(cm.get("is_revenue_share")) or (cm.get("margin_pct") is None and cm.get("gross_margin_pct") is None and cm.get("margin") is None)
        for cm in margins
    )
    rows = []
    for cm in margins:
        name = str(cm.get("category") or cm.get("name") or "Category")[:22]
        rev = float(cm.get("revenue") or cm.get("amount") or 0.0)
        raw_mp = cm.get("share_pct") if is_share_only else (cm.get("margin_pct") or cm.get("gross_margin_pct") or cm.get("margin") or 0.0)
        mp = float(raw_mp or 0.0)
        if not math.isfinite(rev):
            rev = 0.0
        if not math.isfinite(mp):
            mp = 0.0
        rows.append((name, rev, mp))
    if not rows:
        return None
    rows.sort(key=lambda r: r[1], reverse=True)
    top = list(reversed(rows[:8]))
    names = [r[0] for r in top]
    revs = [r[1] for r in top]
    pcts = [r[2] for r in top]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.6, max(2.8, len(names) * 0.36 + 0.9)), sharey=True, dpi=200)
    fig.patch.set_facecolor("#ffffff")
    ax1.set_facecolor("#ffffff")
    ax2.set_facecolor("#ffffff")

    ax1.barh(names, revs, color="#1e3a5f", height=0.55)
    ax1.xaxis.set_major_formatter(ticker.FuncFormatter(_format_rupee_axis))
    ax1.set_xlabel(f"Revenue ({curr})", fontsize=8.0, color="#475569")
    ax1.set_title("Revenue by Category", fontsize=9.8, fontweight="bold", color="#0f172a")
    ax1.grid(True, axis="x", linestyle="--", alpha=0.4, color="#e2e8f0")
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    min_p = min(pcts) if pcts else 0.0
    max_p = max(pcts) if pcts else 20.0
    lo_x = min(0.0, min_p * 1.15)
    hi_x = max(max_p * 1.25, 20.0)
    if hi_x - lo_x < 1.0:
        hi_x = lo_x + 20.0
    ax2.set_xlim(lo_x, hi_x)

    bars2 = ax2.barh(names, pcts, color="#0d7377" if is_share_only else "#059669", height=0.55)
    ax2.set_xlabel("Revenue Share (%)" if is_share_only else "Gross Margin (%)", fontsize=8.0, color="#475569")
    ax2.set_title("Revenue Share %" if is_share_only else "Gross Margin %", fontsize=9.8, fontweight="bold", color="#0f172a")
    ax2.grid(True, axis="x", linestyle="--", alpha=0.4, color="#e2e8f0")
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    span_x = hi_x - lo_x
    for bar in bars2:
        w = bar.get_width()
        tx = min(hi_x - span_x * 0.02, max(lo_x + span_x * 0.02, w + span_x * 0.015 if w >= 0 else w - span_x * 0.015))
        ax2.text(tx, bar.get_y() + bar.get_height() / 2, f"{w:.1f}%", va="center", ha="left" if w >= 0 else "right", fontsize=7.4, color="#0f172a", clip_on=True)

    try:
        fig.tight_layout()
    except Exception:
        pass
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return out_path


def render_charts(
    report_data: ReportData,
    output_dir: Optional[Path] = None,
    progress_callback=None,
    required_keys: Optional[List[str]] = None,
) -> Dict[str, Path]:
    """
    Generate all relevant static chart PNG images for the publication report.
    When `required_keys` is provided, renders only the charts requested by the
    active `ReportBlueprint` (plus standard aliases).
    """
    import uuid
    base_dir = output_dir or (
        Path(settings.reports_dir)
        / "charts"
        / f"{report_data.generated_at.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    )
    base_dir.mkdir(parents=True, exist_ok=True)

    charts: Dict[str, Path] = {}

    chart_tasks = [
        ("period_comparison", "period_comparison.png", render_period_comparison_chart),
        ("monthly_trend", "monthly_trend.png", render_monthly_revenue_chart),
        ("revenue_waterfall", "revenue_waterfall.png", render_revenue_waterfall_chart),
        ("refund_offenders", "refund_offenders.png", render_refund_offenders_chart),
        ("expiry_buckets", "expiry_buckets.png", render_expiry_buckets_chart),
        ("category_margin_vs_revenue", "category_margin_vs_revenue.png", render_category_margin_vs_revenue_chart),
        ("branch_performance", "branch_performance.png", render_branch_performance_chart),
        ("payment_mix", "payment_mix.png", render_payment_mix_donut),
        ("top_products", "top_products.png", render_top_products_chart),
        ("slow_products", "slow_products.png", render_slow_products_chart),
        ("hourly_traffic", "hourly_traffic.png", render_hourly_traffic_chart),
        ("daily_traffic", "daily_traffic.png", render_daily_traffic_chart),
        ("cashier_performance", "cashier_performance.png", render_cashier_performance_chart),
        ("top_debtors", "top_debtors.png", render_top_debtors_chart),
        ("expiry", "expiry_risk.png", render_expiry_chart),
        ("supplier_payables", "supplier_payables.png", render_supplier_payables_chart),
        ("dead_stock", "dead_stock.png", render_dead_stock_chart),
        ("category_margin", "category_margin.png", render_category_margin_chart),
    ]
    aliases = {"monthly_trend": "trend", "top_products": "breakdown", "expiry": "expiry_risk"}
    if required_keys is not None:
        req_set = set(required_keys)
        for primary, alias in aliases.items():
            if alias in req_set:
                req_set.add(primary)
        active_tasks = [t for t in chart_tasks if t[0] in req_set]
    else:
        active_tasks = chart_tasks

    total = max(1, len(active_tasks))
    for index, (key, filename, renderer) in enumerate(active_tasks, start=1):
        path = base_dir / filename
        try:
            if renderer(report_data, path):
                charts[key] = path
                if key in aliases:
                    charts[aliases[key]] = path
        except Exception:
            plt.close("all")
        if progress_callback:
            progress_callback(index / total, f"Rendering report charts ({index}/{total})")

    return charts
