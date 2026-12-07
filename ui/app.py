"""LogPulse dashboard.

Owner: PERSON B (frontend lane).

Reads only the contract outputs in a run directory:
    events.parquet  features.parquet  findings.parquet  metrics.json

So the frontend never has to wait for the detector lanes - point it at a run
directory produced from the synthetic data and build against that.

    streamlit run ui/app.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

st.set_page_config(page_title="LogPulse", page_icon="📈", layout="wide")

SEVERITY_COLOR = {
    "CRITICAL": "#b4232a",
    "HIGH": "#d97706",
    "MEDIUM": "#2563eb",
    "LOW": "#6b7280",
}


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def load_run(run_dir: str) -> dict:
    p = Path(run_dir)
    out: dict = {"run_dir": str(p), "exists": p.exists()}
    for name, key in (
        ("events.parquet", "events"),
        ("features.parquet", "features"),
        ("findings.parquet", "findings"),
        ("findings_raw.parquet", "findings_raw"),
    ):
        f = p / name
        out[key] = pd.read_parquet(f) if f.exists() else None
    for name, key in (("metrics.json", "metrics"), ("pipeline_report.json", "report")):
        f = p / name
        out[key] = json.loads(f.read_text()) if f.exists() else None
    return out


def parse_evidence(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return {}


# ---------------------------------------------------------------------------
# sidebar
# ---------------------------------------------------------------------------

default_dir = os.environ.get("LOGPULSE_RUN_DIR", "data/processed/openstack")
st.sidebar.title("LogPulse")
st.sidebar.caption("Predictive incident intelligence")
run_dir = st.sidebar.text_input("Run directory", value=default_dir)
if st.sidebar.button("Reload", use_container_width=True):
    st.cache_data.clear()

run = load_run(run_dir)

if not run["exists"]:
    st.title("LogPulse")
    st.warning(f"No run found at `{run_dir}`.")
    st.markdown(
        """
Produce one first:

```bash
# no dataset downloaded yet? generate a realistic one with a planted failure
python scripts/make_synthetic.py --out data/raw/synthetic

python scripts/run_pipeline.py --dataset openstack \\
    --logs data/raw/synthetic/openstack_synthetic.log \\
    --labels data/raw/synthetic/anomaly_labels.txt \\
    --out data/processed/synthetic -v
```
"""
    )
    st.stop()

events: pd.DataFrame | None = run["events"]
features: pd.DataFrame | None = run["features"]
findings: pd.DataFrame | None = run["findings"]
metrics: dict | None = run["metrics"]

services = sorted(features["service"].unique()) if features is not None else []
selected = st.sidebar.multiselect("Services", services, default=services)
min_score = st.sidebar.slider("Minimum finding score", 0.0, 1.0, 0.0, 0.05)

if features is not None and selected:
    features = features[features["service"].isin(selected)]
if findings is not None and not findings.empty:
    findings = findings[findings["score"] >= min_score]
    if selected:
        findings = findings[findings["service"].isin(selected)]

# ---------------------------------------------------------------------------
# header KPIs
# ---------------------------------------------------------------------------

st.title("LogPulse")
st.caption(f"Run: `{run_dir}`")

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Log events", f"{len(events):,}" if events is not None else "-")
c2.metric("Services", len(services))
c3.metric("Windows analysed", f"{len(features):,}" if features is not None else "-")
c4.metric("Anomalies found", f"{len(findings):,}" if findings is not None else "0")
if metrics:
    lt = metrics.get("lead_time", {})
    c5.metric(
        "Lead time",
        f"{lt.get('lead_time_minutes', 0):.0f} min" if lt.get("failure_detected") else "n/a",
        help="How early the first high-confidence finding fired, relative to the first labelled failure.",
    )
else:
    c5.metric("Lead time", "n/a")

tab_overview, tab_findings, tab_evidence, tab_eval, tab_agents = st.tabs(
    ["Overview", "Anomalies", "Evidence", "Accuracy", "Agent run"]
)

# ---------------------------------------------------------------------------
# overview
# ---------------------------------------------------------------------------

with tab_overview:
    if features is None or features.empty:
        st.info("No feature table in this run.")
    else:
        st.subheader("Error rate over time, by service")
        fig = px.line(
            features.sort_values("window_start"),
            x="window_start", y="error_rate", color="service",
            labels={"window_start": "", "error_rate": "error rate"},
        )
        if findings is not None and not findings.empty:
            for _, f in findings.nlargest(min(40, len(findings)), "score").iterrows():
                fig.add_vline(
                    x=f["window_start"],
                    line_width=1, line_dash="dot",
                    line_color=SEVERITY_COLOR.get(f["severity"], "#999"),
                )
        fig.update_layout(height=380, margin=dict(t=10, b=10), hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)

        left, right = st.columns(2)
        with left:
            st.subheader("Log volume")
            vol = px.area(
                features.sort_values("window_start"),
                x="window_start", y="log_count", color="service",
                labels={"window_start": "", "log_count": "events"},
            )
            vol.update_layout(height=300, margin=dict(t=10, b=10))
            st.plotly_chart(vol, use_container_width=True)
        with right:
            st.subheader("New log templates (novelty)")
            nov = px.bar(
                features.sort_values("window_start"),
                x="window_start", y="new_template_count", color="service",
                labels={"window_start": "", "new_template_count": "new templates"},
            )
            nov.update_layout(height=300, margin=dict(t=10, b=10))
            st.plotly_chart(nov, use_container_width=True)

        if findings is not None and not findings.empty:
            st.subheader("Anomaly heatmap: service by time")
            pivot = (
                findings.assign(bucket=pd.to_datetime(findings["window_start"]))
                .pivot_table(index="service", columns="bucket", values="score", aggfunc="max")
                .fillna(0)
            )
            heat = go.Figure(
                go.Heatmap(
                    z=pivot.to_numpy(), x=[str(c) for c in pivot.columns],
                    y=pivot.index.tolist(), colorscale="Reds", zmin=0, zmax=1,
                    colorbar=dict(title="score"),
                )
            )
            heat.update_layout(height=120 + 40 * len(pivot), margin=dict(t=10, b=10))
            st.plotly_chart(heat, use_container_width=True)

# ---------------------------------------------------------------------------
# findings
# ---------------------------------------------------------------------------

with tab_findings:
    if findings is None or findings.empty:
        st.success("No anomalies above the current score threshold.")
    else:
        st.subheader(f"{len(findings)} anomalies")
        counts = findings["severity"].value_counts()
        cols = st.columns(4)
        for i, sev in enumerate(["CRITICAL", "HIGH", "MEDIUM", "LOW"]):
            cols[i].metric(sev.title(), int(counts.get(sev, 0)))

        view = findings[
            ["window_start", "service", "severity", "score", "detector", "title",
             "metric", "observed", "baseline", "deviation"]
        ].sort_values(["score"], ascending=False)
        st.dataframe(
            view, use_container_width=True, height=460,
            column_config={
                "score": st.column_config.ProgressColumn("score", min_value=0.0, max_value=1.0),
                "window_start": st.column_config.DatetimeColumn("window"),
            },
        )
        st.download_button(
            "Download findings as CSV",
            view.to_csv(index=False).encode(),
            file_name="logpulse_findings.csv",
            mime="text/csv",
        )

# ---------------------------------------------------------------------------
# evidence
# ---------------------------------------------------------------------------

with tab_evidence:
    if findings is None or findings.empty:
        st.info("Nothing to explain yet.")
    else:
        top = findings.sort_values("score", ascending=False).head(50)
        labels = [
            f"[{r.severity}] {r.service} @ {r.window_start}  (score {r.score:.2f})"
            for r in top.itertuples()
        ]
        pick = st.selectbox("Finding", range(len(labels)), format_func=lambda i: labels[i])
        row = top.iloc[pick]
        ev = parse_evidence(row["evidence"])

        st.markdown(f"### {row['title']}")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Metric", str(ev.get("metric", row.get("metric", "-"))))
        m2.metric("Observed", f"{float(ev.get('observed', 0)):.4g}")
        m3.metric("Baseline", f"{float(ev.get('baseline', 0)):.4g}")
        m4.metric("Deviation", f"{float(ev.get('deviation', 0)):.3g}")

        extra = ev.get("extra", {}) or {}
        voters = extra.get("voting_detectors")
        if voters:
            st.markdown("**Detectors that agreed:** " + ", ".join(f"`{v}`" for v in voters))
            per = extra.get("per_detector_scores", {})
            if per:
                st.bar_chart(pd.Series(per, name="score"))
        if extra.get("spike_classification"):
            st.info(
                f"Spike classification: **{extra['spike_classification']}** - {extra.get('reason', '')}"
            )
        if extra.get("top_contributors"):
            st.markdown("**Features that drove the model score**")
            st.dataframe(pd.DataFrame(extra["top_contributors"]), use_container_width=True)

        cols = st.columns(2)
        with cols[0]:
            if ev.get("affected_components"):
                st.markdown("**Components**")
                st.write(ev["affected_components"])
        with cols[1]:
            if ev.get("affected_nodes"):
                st.markdown("**Nodes**")
                st.write(ev["affected_nodes"])

        if ev.get("top_templates"):
            st.markdown("**Top log templates in this window**")
            st.dataframe(pd.DataFrame(ev["top_templates"]), use_container_width=True)

        if ev.get("sample_lines"):
            st.markdown("**Raw log evidence**")
            st.code("\n".join(ev["sample_lines"]), language="text")

# ---------------------------------------------------------------------------
# evaluation
# ---------------------------------------------------------------------------

with tab_eval:
    if not metrics:
        st.info("No metrics.json in this run. Run the pipeline without --no-eval.")
    else:
        o = metrics["overall"]
        a, b, c, d = st.columns(4)
        a.metric("Precision", f"{o['precision']:.3f}")
        b.metric("Recall", f"{o['recall']:.3f}")
        c.metric("F1", f"{o['f1']:.3f}")
        d.metric("TP / FP / FN", f"{o['tp']} / {o['fp']} / {o['fn']}")

        st.caption(
            f"{metrics['labelled_windows']} labelled windows, "
            f"{metrics['anomalous_windows']} of them anomalous (ground truth from the dataset labels)."
        )

        per = pd.DataFrame(metrics.get("per_detector", []))
        if not per.empty:
            st.subheader("Per detector, and the ensemble")
            st.dataframe(
                per[["detector", "precision", "recall", "f1", "tp", "fp", "fn"]],
                use_container_width=True,
            )
            fig = px.bar(
                per.sort_values("f1"), x="f1", y="detector", orientation="h",
                labels={"f1": "F1", "detector": ""},
            )
            fig.update_layout(height=60 + 28 * len(per), margin=dict(t=10, b=10))
            st.plotly_chart(fig, use_container_width=True)

        lt = metrics.get("lead_time", {})
        if lt.get("failure_detected"):
            st.subheader("Early warning")
            st.success(
                f"First labelled failure at **{lt['first_failure']}**. "
                f"Our earliest finding fired at **{lt['earliest_finding']}** "
                f"on **{lt['earliest_finding_service']}** via `{lt['earliest_finding_detector']}` "
                f"- **{lt['lead_time_minutes']} minutes** of warning."
            )

# ---------------------------------------------------------------------------
# agent run
# ---------------------------------------------------------------------------

with tab_agents:
    report = run.get("report")
    if not report:
        st.info("No pipeline_report.json in this run.")
    else:
        st.subheader("Agent execution")
        st.caption(
            "Each agent is deterministic Python. Detectors run in parallel and vote; "
            "no LLM is involved in detection."
        )
        rows = pd.DataFrame(report["agents"])
        st.dataframe(
            rows[["agent", "ok", "duration_s", "findings", "error"]],
            use_container_width=True,
        )
        fig = px.bar(rows, x="duration_s", y="agent", orientation="h",
                     labels={"duration_s": "seconds", "agent": ""})
        fig.update_layout(height=60 + 34 * len(rows), margin=dict(t=10, b=10))
        st.plotly_chart(fig, use_container_width=True)
        with st.expander("Raw agent stats"):
            st.json(report)
