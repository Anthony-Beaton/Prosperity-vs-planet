"""
Prosperity vs. Planet — Streamlit app
Every chart is backed by a live SQL query against the PostgreSQL database
(results are cached for 5 minutes to stay fast).

Run locally:  streamlit run app.py
"""
from __future__ import annotations

import json
import os

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import psycopg2
import psycopg2.extensions
import streamlit as st

import queries as Q

st.set_page_config(page_title="Prosperity vs. Planet", page_icon="🌍", layout="wide")

# ---------------------------------------------------------------------------
# Design tokens (validated categorical + sequential palette)
# ---------------------------------------------------------------------------
INK, INK_2, GRID, SURFACE = "#191919", "#666666", "#ECECEC", "#FFFFFF"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
NEUTRAL = "#9c9c9c"
BLUES = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

CATEGORY_COLORS = {                       # 3 hues + neutral: safe for a scatter
    "Absolute decoupling": SERIES[0],
    "Relative decoupling": SERIES[2],
    "Emissions outpaced growth": SERIES[1],
    "Economy shrank": NEUTRAL,
}
CATEGORY_ORDER = list(CATEGORY_COLORS)
CATEGORY_HELP = {
    "Absolute decoupling": "Economy grew while CO₂ fell",
    "Relative decoupling": "CO₂ grew, but slower than the economy",
    "Emissions outpaced growth": "CO₂ grew as fast or faster than the economy",
    "Economy shrank": "GDP fell over the period",
}
INCOME_COLORS = {                         # ordinal blue ramp, poorest = lightest
    "Low income": "#84b9f3",
    "Lower middle income": "#338ced",
    "Upper middle income": "#1b64be",
    "High income": "#0e3d7e",
    "Not classified": NEUTRAL,
}

st.markdown(
    f"""
    <style>
      .block-container {{ padding-top: 2rem; max-width: 1300px; }}
      .hero h1 {{ font-size: 2.4rem; margin-bottom: .1rem; letter-spacing: -.02em; }}
      .hero p  {{ color: {INK_2}; font-size: 1.1rem; margin-top: 0; }}
      div[data-testid="stMetric"] {{
          background: {SURFACE}; border: 1px solid {GRID}; border-radius: 12px;
          padding: 14px 16px; box-shadow: 0 1px 2px rgba(0,0,0,.04);
      }}
      div[data-testid="stMetricLabel"] p {{ color: {INK_2}; font-size: .85rem; }}
      .pill {{ display:inline-block; padding:2px 10px; border-radius:999px; font-size:.8rem;
               background:#EEF4FC; color:#1757ac; margin-right:6px; }}
      .note {{ color:{INK_2}; font-size:.85rem; }}
      .cat-card {{ border:1px solid {GRID}; border-radius:12px; padding:12px 14px; background:{SURFACE}; }}
      .cat-card .swatch {{ display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:6px; }}
      .cat-card .big {{ font-size:1.7rem; font-weight:650; color:{INK}; }}
      .cat-card .sub {{ color:{INK_2}; font-size:.82rem; }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Database access
# ---------------------------------------------------------------------------
# Return NUMERIC columns as float instead of Decimal.
_DEC2FLOAT = psycopg2.extensions.new_type(
    psycopg2.extensions.DECIMAL.values, "DEC2FLOAT",
    lambda v, cur: float(v) if v is not None else None)
psycopg2.extensions.register_type(_DEC2FLOAT)


def database_url() -> str:
    try:
        return st.secrets["DATABASE_URL"]
    except Exception:
        url = os.environ.get("DATABASE_URL")
        if not url:
            st.error("No database configured. Add DATABASE_URL to .streamlit/secrets.toml (see README).")
            st.stop()
        return url


@st.cache_resource(show_spinner=False)
def get_conn():
    conn = psycopg2.connect(database_url(), connect_timeout=10)
    conn.autocommit = True          # every query sees the latest committed data
    return conn


@st.cache_data(ttl=300, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run a live query. Tuples in params become Postgres arrays."""
    params = tuple(list(p) if isinstance(p, tuple) else p for p in params)
    for attempt in (1, 2):
        try:
            conn = get_conn()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cols = [d.name for d in cur.description]
                return pd.DataFrame(cur.fetchall(), columns=cols)
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            get_conn.clear()        # connection dropped (e.g. pooler idle timeout): reconnect once
            if attempt == 2:
                raise


def style(fig: go.Figure, height: int = 420) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=100, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, system-ui, -apple-system, Segoe UI, sans-serif", color=INK, size=13),
        title=dict(font=dict(size=15, color=INK), x=0, xanchor="left", y=0.98, yref="container", yanchor="top"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, title_text=""),
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=GRID, font=dict(color=INK)),
    )
    fig.update_xaxes(gridcolor=GRID, zeroline=False, linecolor="#d0d0d0", tickfont=dict(color=INK_2))
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor="#d0d0d0", tickfont=dict(color=INK_2))
    return fig


def fmt_num(x, digits=1, suffix=""):
    if x is None or pd.isna(x):
        return "—"
    for div, unit in ((1e12, " T"), (1e9, " B"), (1e6, " M")):
        if abs(x) >= div:
            return f"{x / div:,.{digits}f}{unit}{suffix}"
    return f"{x:,.{digits}f}{suffix}"


def pct_delta(new, old):
    if new is None or old is None or pd.isna(new) or pd.isna(old) or old == 0:
        return None
    return f"{100 * (new / old - 1):+.1f}%"


# ---------------------------------------------------------------------------
# Sidebar filters
# ---------------------------------------------------------------------------
try:
    bounds = query(Q.YEAR_BOUNDS).iloc[0]
except Exception as exc:  # noqa: BLE001
    st.error(f"Could not reach the database: {exc}")
    st.stop()

if pd.isna(bounds["last_year"]):
    st.warning("The database is empty. Run `python etl.py` first (see README).")
    st.stop()

FIRST, LAST = int(bounds["first_year"]), int(bounds["last_year"])
all_regions = query(Q.REGIONS)["region_name"].tolist()

with st.sidebar:
    st.markdown("### 🌍 Prosperity vs. Planet")
    st.caption("Filters apply to every tab.")
    year = st.slider("Snapshot year", FIRST, LAST, LAST,
                     help="Latest year shown is the last one where emissions and GDP cover at least 90% of the world's people.")
    period = st.slider("Comparison period", FIRST, LAST, (max(FIRST, 2005), LAST),
                       help="Used for decoupling: growth from the first year to the second.")
    regions = st.multiselect("Regions", all_regions, default=all_regions)
    min_pop_m = st.select_slider("Hide countries smaller than", options=[0, 0.5, 1, 5, 10, 50],
                                 value=1, format_func=lambda v: "Show all" if v == 0 else f"{v} M people")
    st.divider()
    st.markdown(
        '<span class="note">Data: World Bank WDI (GDP, population, life expectancy) and '
        "Our World in Data (CO₂, energy mix). Live from PostgreSQL.</span>",
        unsafe_allow_html=True,
    )

if not regions:
    st.info("Pick at least one region in the sidebar.")
    st.stop()
if period[0] >= period[1]:
    st.info("Choose a comparison period that spans at least two years.")
    st.stop()

REG = tuple(regions)
MIN_POP = min_pop_m * 1_000_000

# ---------------------------------------------------------------------------
# Header + world KPIs
# ---------------------------------------------------------------------------
st.markdown(
    '<div class="hero"><h1>Prosperity vs. Planet</h1>'
    "<p>Can countries grow richer and live longer while emitting less CO₂? "
    "Explore three decades of data for every country.</p></div>",
    unsafe_allow_html=True,
)

base_year = max(FIRST, year - 10)
w = query(Q.WORLD_KPIS, (base_year, year)).set_index("year")
now, then = w.loc[year], (w.loc[base_year] if base_year in w.index else None)
get = (lambda row, col: None if row is None else row[col])

k1, k2, k3, k4 = st.columns(4)
k1.metric(f"World CO₂ emissions, {year}", f"{now['co2_mt'] / 1000:.1f} Gt",
          pct_delta(now["co2_mt"], get(then, "co2_mt")), delta_color="inverse",
          help=f"Change vs {base_year}. Fossil fuels and industry; excludes land use.")
k2.metric("CO₂ per person", f"{now['co2_t_pc']:.2f} t",
          pct_delta(now["co2_t_pc"], get(then, "co2_t_pc")), delta_color="inverse",
          help="Total CO₂ ÷ total population (not an average of country ratios).")
k3.metric("GDP per person", f"${now['gdp_pc']:,.0f}",
          pct_delta(now["gdp_pc"], get(then, "gdp_pc")),
          help="Constant 2015 US$, so growth is real, not inflation.")
k4.metric("Life expectancy", f"{now['life_exp']:.1f} yrs",
          None if then is None else f"{now['life_exp'] - then['life_exp']:+.1f} yrs",
          help="Population-weighted average across countries.")
st.caption(f"Changes compared with {base_year}. World figures cover {now['pop_coverage_pct']:.0f}% of the population "
           "with both emissions and GDP data.")

tab_map, tab_dec, tab_country, tab_health, tab_data = st.tabs(
    ["🗺️  World map", "📉  Decoupling", "🔎  Country explorer", "❤️  Health vs. emissions", "🧪  Data & method"])

# ---------------------------------------------------------------------------
# Tab 1: World map
# ---------------------------------------------------------------------------
METRICS = {
    "CO₂ per person (tonnes)": ("co2_t_pc", ".1f"),
    "Carbon intensity (kg CO₂ per $ of GDP)": ("kg_co2_per_usd", ".2f"),
    "GDP per person (constant 2015 US$)": ("gdp_pc", ",.0f"),
    "Life expectancy (years)": ("life_exp", ".1f"),
    "Renewables share of energy (%)": ("renew_share", ".1f"),
}
with tab_map:
    metric_label = st.radio("Color countries by", list(METRICS), horizontal=True, label_visibility="collapsed")
    col, fmt = METRICS[metric_label]
    snap = query(Q.SNAPSHOT, (year, REG, MIN_POP))
    shown = snap.dropna(subset=[col])

    if shown.empty:
        st.info("No countries have this measure for the selected year and filters.")
    else:
        left, right = st.columns([2.2, 1])
        with left:
            hi = shown[col].quantile(0.97)   # keep outliers from washing out the map
            fig = px.choropleth(
                shown, locations="iso3", color=col, hover_name="country_name",
                hover_data={"iso3": False, col: f":{fmt}", "region_name": True},
                color_continuous_scale=BLUES, range_color=(shown[col].min(), hi),
                labels={col: metric_label.split(" (")[0], "region_name": "Region"},
            )
            fig.update_geos(projection_type="natural earth", showframe=False, showcoastlines=False,
                            showcountries=True, countrycolor=SURFACE, showland=True, landcolor="#EFEFEF",
                            bgcolor="rgba(0,0,0,0)", lataxis_range=[-58, 85])
            fig.update_layout(coloraxis_colorbar=dict(title="", thickness=10, len=0.6))
            st.plotly_chart(style(fig, 460).update_layout(title=f"{metric_label}, {year}"),
                            config={"scrollZoom": False})
            st.caption(f"{len(shown)} countries with data. Grey = no data or filtered out.")

        with right:
            top = shown.nlargest(12, col).sort_values(col)
            fig = px.bar(top, x=col, y="country_name", orientation="h", text=col,
                         labels={col: "", "country_name": ""}, color_discrete_sequence=[SERIES[0]])
            fig.update_traces(texttemplate=f"%{{x:{fmt}}}", textposition="outside", cliponaxis=False,
                              marker_cornerradius=4, hovertemplate="%{y}: %{x:" + fmt + "}<extra></extra>")
            fig.update_xaxes(showgrid=False, showticklabels=False)
            st.plotly_chart(style(fig, 460).update_layout(title="Highest 12"))

    st.markdown("#### How regions have changed")
    trend = query(Q.REGION_TREND, (FIRST, LAST))
    trend = trend[trend["region_name"].isin(regions + ["World"])]
    color_map = {r: SERIES[i % len(SERIES)] for i, r in enumerate(all_regions)} | {"World": INK}
    fig = px.line(trend, x="year", y="co2_t_pc", color="region_name", color_discrete_map=color_map,
                  labels={"co2_t_pc": "CO₂ per person (t)", "year": "", "region_name": ""})
    fig.update_traces(line_width=2, hovertemplate="%{fullData.name}: %{y:.2f} t<extra></extra>")
    fig.for_each_trace(lambda t: t.update(line_dash="dot", line_width=2.5) if t.name == "World" else None)
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(style(fig, 380).update_layout(title="CO₂ per person by region (total CO₂ ÷ total people)"))

# ---------------------------------------------------------------------------
# Tab 2: Decoupling
# ---------------------------------------------------------------------------
with tab_dec:
    p0, p1 = period
    st.markdown(f"#### Did the economy grow while emissions fell? &nbsp; <span class='pill'>{p0} → {p1}</span>",
                unsafe_allow_html=True)
    dec = query(Q.DECOUPLING, (p0, p1, REG, MIN_POP))
    share = query(Q.DECOUPLING_POP_SHARE, (p0, p1)).set_index("category")

    if dec.empty:
        st.info("No countries have GDP and CO₂ data for both of those years with the current filters.")
    else:
        cards = st.columns(4)
        for card, cat in zip(cards, CATEGORY_ORDER):
            n = int((dec["category"] == cat).sum())
            world_share = share["pop_share_pct"].get(cat, 0.0)
            card.markdown(
                f"<div class='cat-card'><div><span class='swatch' style='background:{CATEGORY_COLORS[cat]}'></span>"
                f"<b>{cat}</b></div><div class='big'>{n}</div>"
                f"<div class='sub'>countries shown · {world_share:.0f}% of people worldwide<br>{CATEGORY_HELP[cat]}</div></div>",
                unsafe_allow_html=True)

        st.write("")
        lo = min(dec["gdp_cagr_pct"].quantile(0.02), dec["co2_cagr_pct"].quantile(0.02), -1) - 1
        hi = max(dec["gdp_cagr_pct"].quantile(0.98), dec["co2_cagr_pct"].quantile(0.98), 1) + 1
        biggest = set(dec.nlargest(10, "population")["iso3"])
        dec["label"] = dec.apply(lambda r: r["country_name"] if r["iso3"] in biggest else "", axis=1)

        fig = px.scatter(
            dec, x="gdp_cagr_pct", y="co2_cagr_pct", size="population", size_max=45,
            color="category", color_discrete_map=CATEGORY_COLORS, category_orders={"category": CATEGORY_ORDER},
            text="label", hover_name="country_name",
            custom_data=["gdp_change_pct", "co2_change_pct", "region_rank", "region_name"],
            labels={"gdp_cagr_pct": "Economy: average growth per year (%)",
                    "co2_cagr_pct": "CO₂ emissions: average growth per year (%)", "category": ""},
        )
        fig.update_traces(
            textposition="top center", textfont=dict(size=11, color=INK),
            marker=dict(line=dict(width=1.5, color=SURFACE), opacity=0.9),
            hovertemplate="<b>%{hovertext}</b><br>GDP %{x:+.1f}%/yr (%{customdata[0]:+.0f}% total)"
                          "<br>CO₂ %{y:+.1f}%/yr (%{customdata[1]:+.0f}% total)"
                          "<br>#%{customdata[2]} in %{customdata[3]}<extra></extra>")
        fig.add_shape(type="line", x0=lo, y0=lo, x1=hi, y1=hi, line=dict(color=NEUTRAL, dash="dash", width=1))
        fig.add_hline(y=0, line_color="#bdbdbd", line_width=1)
        fig.add_vline(x=0, line_color="#bdbdbd", line_width=1)
        fig.add_annotation(x=hi, y=lo, text="Richer <b>and</b> cleaner →", showarrow=False,
                           xanchor="right", yanchor="bottom", font=dict(color=SERIES[0], size=12))
        fig.add_annotation(x=hi, y=hi, text="CO₂ = GDP growth", showarrow=False,
                           xanchor="right", yanchor="top", font=dict(color=INK_2, size=11))
        fig.update_xaxes(range=[lo, hi]).update_yaxes(range=[lo, hi])
        st.plotly_chart(style(fig, 560).update_layout(
            title="Each bubble is a country (size = population). Below the dashed line, the economy outgrew its emissions."))

        st.markdown("##### Ranking: largest gap between economic growth and emissions growth")
        table = dec[["country_name", "region_name", "category", "gdp_cagr_pct", "co2_cagr_pct",
                     "decoupling_gap", "co2_t_pc_end", "region_rank"]]
        st.dataframe(
            table, hide_index=True, height=420,
            column_config={
                "country_name": "Country",
                "region_name": "Region",
                "category": "Outcome",
                "gdp_cagr_pct": st.column_config.NumberColumn("GDP growth / yr", format="%.2f%%"),
                "co2_cagr_pct": st.column_config.NumberColumn("CO₂ growth / yr", format="%.2f%%"),
                "decoupling_gap": st.column_config.NumberColumn(
                    "Gap (pts)", format="%.2f", help="GDP growth minus CO₂ growth, percentage points per year"),
                "co2_t_pc_end": st.column_config.NumberColumn(f"CO₂ per person {p1} (t)", format="%.1f"),
                "region_rank": st.column_config.NumberColumn("Rank in region", format="#%d"),
            },
        )
        st.caption("Growth is compound annual growth of total GDP (constant 2015 US$) and total CO₂. "
                   "Countries missing either end year are left out rather than estimated.")

# ---------------------------------------------------------------------------
# Tab 3: Country explorer
# ---------------------------------------------------------------------------
with tab_country:
    countries = query(Q.COUNTRIES)
    names = countries["country_name"].tolist()
    default = names.index("United States") if "United States" in names else 0
    name = st.selectbox("Country", names, index=default)
    iso3 = countries.loc[countries["country_name"] == name, "iso3"].iloc[0]

    latest = query(Q.COUNTRY_LATEST, (iso3,))
    peak = query(Q.COUNTRY_PEAK, (iso3,))
    rank = query(Q.DECOUPLING, (period[0], period[1], tuple(all_regions), 0))
    rank = rank[rank["iso3"] == iso3]

    if not latest.empty:
        r = latest.iloc[0]
        st.markdown(f"<span class='pill'>{r['region_name']}</span><span class='pill'>{r['income_name'] or 'Income not classified'}</span>"
                    f"<span class='note'>Latest complete year: {int(r['year'])}</span>", unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("GDP per person", f"${r['gdp_pc']:,.0f}")
        c2.metric("CO₂ per person", f"{r['co2_t_pc']:.2f} t")
        if not peak.empty:
            p = peak.iloc[0]
            c3.metric("Emissions peak", str(int(p["peak_year"])),
                      f"{p['pct_vs_peak']:+.0f}% vs peak" if p["pct_vs_peak"] < -0.5 else "At or near peak",
                      delta_color="inverse" if p["pct_vs_peak"] < -0.5 else "off")
        if not rank.empty:
            k = rank.iloc[0]
            short = {"Absolute decoupling": "Absolute", "Relative decoupling": "Relative",
                     "Emissions outpaced growth": "Outpaced", "Economy shrank": "Shrank"}
            c4.metric(f"Decoupling {period[0]}–{period[1]}", short.get(k["category"], k["category"]),
                      f"#{int(k['region_rank'])} in region", delta_color="off")
        else:
            c4.metric(f"Decoupling {period[0]}–{period[1]}", "No data")

    a, b = st.columns(2)
    with a:
        idx = query(Q.COUNTRY_INDEXED, (iso3, period[0]))
        if idx.empty:
            st.info("Not enough data to index this country over the selected period.")
        else:
            long = idx.melt("year", var_name="series", value_name="index")
            fig = px.line(long, x="year", y="index", color="series",
                          color_discrete_sequence=SERIES[:3], labels={"index": "", "year": "", "series": ""})
            fig.add_hline(y=100, line_color="#bdbdbd", line_width=1)
            fig.update_traces(line_width=2, hovertemplate="%{fullData.name}: %{y:.0f}<extra></extra>")
            fig.update_layout(hovermode="x unified")
            st.plotly_chart(style(fig, 380).update_layout(
                title=f"Growth since {int(idx['year'].iloc[0])} (index, start = 100)"))
    with b:
        peers = query(Q.COUNTRY_VS_PEERS, (iso3,))
        if not peers.empty:
            region_name = latest.iloc[0]["region_name"] if not latest.empty else "Region"
            long = peers.rename(columns={"country": name, "region": region_name, "world": "World"}) \
                        .melt("year", var_name="series", value_name="t")
            fig = px.line(long, x="year", y="t", color="series",
                          color_discrete_map={name: SERIES[0], region_name: SERIES[1], "World": NEUTRAL},
                          labels={"t": "", "year": "", "series": ""})
            fig.update_traces(line_width=2, hovertemplate="%{fullData.name}: %{y:.2f} t<extra></extra>")
            fig.update_layout(hovermode="x unified")
            st.plotly_chart(style(fig, 380).update_layout(title="CO₂ per person (tonnes) vs. region and world"))

    energy = query(Q.COUNTRY_ENERGY, (iso3,))
    if not energy.empty:
        long = energy.melt("year", var_name="source", value_name="share")
        fig = px.line(long, x="year", y="share", color="source",
                      color_discrete_map={"Renewables": SERIES[2], "Fossil fuels": SERIES[1]},
                      labels={"share": "", "year": "", "source": ""})
        fig.update_traces(line_width=2, hovertemplate="%{fullData.name}: %{y:.1f}%<extra></extra>")
        fig.update_yaxes(ticksuffix="%", range=[0, 100])
        fig.update_layout(hovermode="x unified")
        st.plotly_chart(style(fig, 320).update_layout(title="Energy mix: share of primary energy"))

# ---------------------------------------------------------------------------
# Tab 4: Health vs. emissions
# ---------------------------------------------------------------------------
with tab_health:
    st.markdown("#### Does a long life require a high-carbon lifestyle?")
    animate = st.toggle(f"Animate {FIRST}–{LAST}", value=False)
    yr_range = (FIRST, LAST) if animate else (year, year)
    health = query(Q.HEALTH, (MIN_POP, REG, *yr_range))
    stats = query(Q.HEALTH_STATS, (year, year, MIN_POP, REG)).iloc[0]

    if health.empty:
        st.info("No countries match the filters.")
    else:
        fig = px.scatter(
            health, x="co2_t_pc", y="life_exp", size="population", size_max=50,
            color="income_name", color_discrete_map=INCOME_COLORS,
            category_orders={"income_name": list(INCOME_COLORS)},
            hover_name="country_name", log_x=True,
            animation_frame="year" if animate else None, animation_group="iso3" if animate else None,
            range_x=[0.02, 60], range_y=[40, 90],
            labels={"co2_t_pc": "CO₂ per person (tonnes, log scale)", "life_exp": "Life expectancy (years)",
                    "income_name": ""},
        )
        fig.update_traces(marker=dict(line=dict(width=1, color=SURFACE), opacity=0.85),
                          hovertemplate="<b>%{hovertext}</b><br>%{x:.2f} t CO₂ per person"
                                        "<br>%{y:.1f} years<extra></extra>")
        if not animate and pd.notna(stats["world_co2_t_pc"]):
            fig.add_vline(x=stats["world_co2_t_pc"], line_dash="dash", line_color=NEUTRAL)
            fig.add_hline(y=75, line_dash="dot", line_color=NEUTRAL)
        st.plotly_chart(style(fig, 580).update_layout(
            title="Each bubble is a country (size = population, color = World Bank income group)"))
        if not animate:
            st.caption("Dashed line: world CO₂ per person. Dotted line: 75-year life expectancy.")

        s1, s2 = st.columns([1, 2])
        if pd.notna(stats["r_log"]):
            s1.metric(f"Correlation, {year}", f"r = {stats['r_log']:.2f}",
                      help="Pearson correlation between log CO₂ per person and life expectancy, "
                           f"across {int(stats['n'])} countries.")
        s2.markdown(
            f"**{int(stats['sweet_spot_n'] or 0)} countries** reached a life expectancy of 75+ years "
            f"while emitting less than the world average ({stats['world_co2_t_pc']:.1f} t per person) in {year}."
            if pd.notna(stats["world_co2_t_pc"]) else "")
        if stats["sweet_spot_names"]:
            with s2.expander("Show them"):
                st.write(stats["sweet_spot_names"])

# ---------------------------------------------------------------------------
# Tab 5: Data & method
# ---------------------------------------------------------------------------
with tab_data:
    counts = query(Q.DB_COUNTS).iloc[0]
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Countries", f"{int(counts['countries']):,}")
    d2.metric("Indicators", f"{int(counts['indicators']):,}")
    d3.metric("Observations", f"{int(counts['observations']):,}")
    d4.metric("Source code mappings", f"{int(counts['aliases']):,}")

    cov = query(Q.COVERAGE, (FIRST, LAST))
    if not cov.empty:
        grid = cov.pivot(index="indicator", columns="year", values="pct_of_countries")
        fig = px.imshow(grid, color_continuous_scale=BLUES, zmin=0, zmax=100, aspect="auto",
                        labels=dict(color="% of countries", x="", y=""))
        fig.update_traces(hovertemplate="%{y}<br>%{x}: %{z:.0f}% of countries<extra></extra>", xgap=2, ygap=2)
        fig.update_layout(coloraxis_colorbar=dict(thickness=10, ticksuffix="%"))
        st.plotly_chart(style(fig, 300).update_layout(title="Data coverage: share of countries with a value"))

    st.markdown("##### Pipeline runs")
    runs = query(Q.ETL_RUNS)
    if runs.empty:
        st.caption("No ETL runs logged yet.")
    else:
        st.dataframe(runs.drop(columns=["notes"]), hide_index=True)
        last_ok = runs[runs["status"] == "succeeded"].head(1)
        if not last_ok.empty and last_ok.iloc[0]["notes"]:
            with st.expander("What the last run cleaned up"):
                report = json.loads(last_ok.iloc[0]["notes"])
                st.dataframe(pd.DataFrame(sorted(report.items()), columns=["Check", "Rows"]), hide_index=True)

    st.markdown(
        """
        ##### How it works
        1. **Extract**: `etl.py` downloads World Bank indicators (API) and Our World in Data CSVs.
        2. **Transform**: drops aggregates such as *World* and *High income*, maps OWID codes to World Bank
           ISO3 codes (e.g. `OWID_KOS` → `XKX`), validates ranges, removes duplicates and reshapes wide
           files into one long fact table.
        3. **Load**: one transaction upserts dimensions, merges facts through a staging table and removes
           stale rows, so re-running never duplicates data. A materialized view is then refreshed.
        4. **Derive**: SQL views compute per-person and per-dollar measures, population-weighted regional
           totals, year-over-year growth and the decoupling classification.
        """
    )
