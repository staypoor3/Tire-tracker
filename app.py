import os
import sqlite3
from contextlib import closing
from datetime import date, datetime
import pandas as pd
import streamlit as st
import matplotlib.pyplot as plt

APP_TITLE = "TreadTrackr"
SQLITE_PATH = "tread_tracker.db"

# ---------------------------
# Storage backend
# ---------------------------
DB_URL = os.environ.get("DATABASE_URL", "").strip()  # optional (Supabase / Postgres). If blank => SQLite.

def is_postgres():
    return DB_URL.lower().startswith("postgres")

def db():
    if is_postgres():
        import psycopg2
        return psycopg2.connect(DB_URL)
    return sqlite3.connect(SQLITE_PATH, check_same_thread=False)

def _table_has_column(conn, table: str, column: str) -> bool:
    if is_postgres():
        with conn.cursor() as cur:
            cur.execute("""
                SELECT 1
                FROM information_schema.columns
                WHERE table_name = %s AND column_name = %s
                LIMIT 1
            """, (table, column))
            return cur.fetchone() is not None
    # sqlite
    c = conn.cursor()
    c.execute(f"PRAGMA table_info({table});")
    cols = [r[1] for r in c.fetchall()]
    return column in cols

def init_db():
    with closing(db()) as conn:
        cur = conn.cursor()

        if is_postgres():
            cur.execute("""
            CREATE TABLE IF NOT EXISTS vans (
                id SERIAL PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                vin TEXT,
                plate TEXT,
                notes TEXT,
                active BOOLEAN NOT NULL DEFAULT TRUE
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id SERIAL PRIMARY KEY,
                van_id INTEGER NOT NULL REFERENCES vans(id) ON DELETE CASCADE,
                measured_at TIMESTAMPTZ NOT NULL,
                odometer INTEGER,
                axle SMALLINT NOT NULL,
                side CHAR(1) NOT NULL,            -- L or R
                dual CHAR(1) NOT NULL,            -- S (single), I (inner), O (outer)
                zone CHAR(1) NOT NULL DEFAULT 'C',-- I/C/O (inner/center/outer)
                depth DOUBLE PRECISION NOT NULL,
                unit TEXT NOT NULL,               -- '32nds' or 'mm'
                measured_by TEXT,
                notes TEXT
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)
        else:
            cur.execute("""
            CREATE TABLE IF NOT EXISTS vans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                vin TEXT,
                plate TEXT,
                notes TEXT,
                active INTEGER NOT NULL DEFAULT 1
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                van_id INTEGER NOT NULL,
                measured_at TEXT NOT NULL, -- ISO datetime
                odometer INTEGER,
                axle INTEGER NOT NULL,
                side TEXT NOT NULL,        -- L or R
                dual TEXT NOT NULL,        -- S/I/O
                zone TEXT NOT NULL DEFAULT 'C',
                depth REAL NOT NULL,
                unit TEXT NOT NULL,
                measured_by TEXT,
                notes TEXT,
                FOREIGN KEY(van_id) REFERENCES vans(id)
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)

        # Migration safety for older DBs (adds axle/side/dual/zone if missing)
        for col, ddl in [
            ("axle", "INTEGER NOT NULL DEFAULT 1"),
            ("side", "TEXT NOT NULL DEFAULT 'L'"),
            ("dual", "TEXT NOT NULL DEFAULT 'S'"),
            ("zone", "TEXT NOT NULL DEFAULT 'C'"),
        ]:
            if not _table_has_column(conn, "readings", col):
                if is_postgres():
                    # Postgres ALTER needs type only
                    if col == "axle":
                        cur.execute("ALTER TABLE readings ADD COLUMN axle SMALLINT NOT NULL DEFAULT 1;")
                    elif col == "side":
                        cur.execute("ALTER TABLE readings ADD COLUMN side CHAR(1) NOT NULL DEFAULT 'L';")
                    elif col == "dual":
                        cur.execute("ALTER TABLE readings ADD COLUMN dual CHAR(1) NOT NULL DEFAULT 'S';")
                    elif col == "zone":
                        cur.execute("ALTER TABLE readings ADD COLUMN zone CHAR(1) NOT NULL DEFAULT 'C';")
                else:
                    cur.execute(f"ALTER TABLE readings ADD COLUMN {col} {ddl};")

        conn.commit()

# ---------------------------
# Settings
# ---------------------------
def get_setting(key: str, default: str) -> str:
    with closing(db()) as conn:
        cur = conn.cursor()
        cur.execute("SELECT value FROM settings WHERE key = %s" if is_postgres() else "SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur.execute(
            "INSERT INTO settings(key,value) VALUES(%s,%s)" if is_postgres() else "INSERT INTO settings(key,value) VALUES(?,?)",
            (key, default)
        )
        conn.commit()
        return default

def set_setting(key: str, value: str):
    with closing(db()) as conn:
        cur = conn.cursor()
        if is_postgres():
            cur.execute("""
                INSERT INTO settings(key,value) VALUES(%s,%s)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """, (key, value))
        else:
            cur.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))
        conn.commit()

# ---------------------------
# Vans
# ---------------------------
def list_vans(active_only=True) -> pd.DataFrame:
    with closing(db()) as conn:
        q = "SELECT id, name, vin, plate, notes, active FROM vans"
        if active_only:
            q += " WHERE active = TRUE" if is_postgres() else " WHERE active = 1"
        q += " ORDER BY name"
        return pd.read_sql_query(q, conn)

def upsert_van(name, vin="", plate="", notes="", active=True, van_id=None):
    with closing(db()) as conn:
        cur = conn.cursor()
        if van_id is None:
            cur.execute(
                "INSERT INTO vans(name, vin, plate, notes, active) VALUES(%s,%s,%s,%s,%s)" if is_postgres()
                else "INSERT INTO vans(name, vin, plate, notes, active) VALUES(?,?,?,?,?)",
                (name.strip(), vin.strip(), plate.strip(), notes.strip(), bool(active) if is_postgres() else int(active))
            )
        else:
            cur.execute(
                "UPDATE vans SET name=%s, vin=%s, plate=%s, notes=%s, active=%s WHERE id=%s" if is_postgres()
                else "UPDATE vans SET name=?, vin=?, plate=?, notes=?, active=? WHERE id=?",
                (name.strip(), vin.strip(), plate.strip(), notes.strip(), bool(active) if is_postgres() else int(active), int(van_id))
            )
        conn.commit()

def delete_van(van_id: int):
    with closing(db()) as conn:
        cur = conn.cursor()
        # readings cascade in Postgres; sqlite needs explicit
        if not is_postgres():
            cur.execute("DELETE FROM readings WHERE van_id=?", (int(van_id),))
        cur.execute("DELETE FROM vans WHERE id=%s" if is_postgres() else "DELETE FROM vans WHERE id=?", (int(van_id),))
        conn.commit()

# ---------------------------
# Tire model (dually + optional 3rd axle)
# ---------------------------
def build_positions(axle_count: int):
    """
    Returns list of dicts, each representing one tire:
    axle: 1..axle_count
    side: L/R
    dual: S/I/O  (S=single, I=inner, O=outer)
    label: e.g., A2-LI, A3-RO
    """
    positions = []
    for axle in range(1, axle_count + 1):
        if axle == 1:
            # steer axle - single tires
            for side in ("L", "R"):
                positions.append({"axle": axle, "side": side, "dual": "S", "label": f"A{axle}-{side}"})
        else:
            # dually axles
            for side in ("L", "R"):
                for dual, dlab in (("I", "I"), ("O", "O")):
                    positions.append({"axle": axle, "side": side, "dual": dual, "label": f"A{axle}-{side}{dlab}"})
    return positions

def zones_for(mode: str):
    # mode: "Center only" or "Inner/Center/Outer"
    return ["C"] if mode == "Center only" else ["I", "C", "O"]

def zone_label(z):
    return {"I":"Inner", "C":"Center", "O":"Outer"}.get(z, z)

# ---------------------------
# Readings
# ---------------------------
def add_check(van_id: int, measured_at: datetime, odometer, unit: str, measured_by: str, notes: str, readings: list):
    """
    readings: list of dicts: {axle, side, dual, zone, depth}
    """
    with closing(db()) as conn:
        cur = conn.cursor()
        for r in readings:
            depth = r.get("depth")
            if depth is None:
                continue
            params = (
                int(van_id),
                measured_at.isoformat(timespec="seconds") if not is_postgres() else measured_at,
                None if odometer in ("", None) else int(odometer),
                int(r["axle"]),
                str(r["side"]),
                str(r["dual"]),
                str(r["zone"]),
                float(depth),
                str(unit),
                (measured_by or "").strip(),
                (notes or "").strip(),
            )
            if is_postgres():
                cur.execute("""
                    INSERT INTO readings(van_id, measured_at, odometer, axle, side, dual, zone, depth, unit, measured_by, notes)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, params)
            else:
                cur.execute("""
                    INSERT INTO readings(van_id, measured_at, odometer, axle, side, dual, zone, depth, unit, measured_by, notes)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """, params)
        conn.commit()

def latest_by_tire(van_id: int) -> pd.DataFrame:
    """
    Latest reading per tire+zone (based on axle/side/dual/zone).
    """
    with closing(db()) as conn:
        if is_postgres():
            q = """
            WITH latest AS (
              SELECT axle, side, dual, zone, MAX(measured_at) AS max_t
              FROM readings
              WHERE van_id = %s
              GROUP BY axle, side, dual, zone
            )
            SELECT r.axle, r.side, r.dual, r.zone, r.depth, r.unit, r.measured_at, r.odometer
            FROM readings r
            JOIN latest l
              ON r.axle=l.axle AND r.side=l.side AND r.dual=l.dual AND r.zone=l.zone AND r.measured_at=l.max_t
            WHERE r.van_id = %s
            ORDER BY r.axle, r.side, r.dual, r.zone;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id), int(van_id)))
        else:
            q = """
            WITH latest AS (
              SELECT axle, side, dual, zone, MAX(measured_at) AS max_t
              FROM readings
              WHERE van_id = ?
              GROUP BY axle, side, dual, zone
            )
            SELECT r.axle, r.side, r.dual, r.zone, r.depth, r.unit, r.measured_at, r.odometer
            FROM readings r
            JOIN latest l
              ON r.axle=l.axle AND r.side=l.side AND r.dual=l.dual AND r.zone=l.zone AND r.measured_at=l.max_t
            WHERE r.van_id = ?
            ORDER BY r.axle, r.side, r.dual, r.zone;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id), int(van_id)))

def last_n_checks_min(van_id: int, n: int = 2) -> pd.DataFrame:
    # "check" = timestamp group, min depth across all tires+zones at that timestamp
    with closing(db()) as conn:
        if is_postgres():
            q = """
            SELECT measured_at,
                   MIN(depth) AS min_depth,
                   MAX(unit) AS unit
            FROM readings
            WHERE van_id = %s
            GROUP BY measured_at
            ORDER BY measured_at DESC
            LIMIT %s;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id), int(n)))
        else:
            q = """
            SELECT measured_at,
                   MIN(depth) AS min_depth,
                   MAX(unit) AS unit
            FROM readings
            WHERE van_id = ?
            GROUP BY measured_at
            ORDER BY measured_at DESC
            LIMIT ?;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id), int(n)))

def history(van_id: int) -> pd.DataFrame:
    with closing(db()) as conn:
        if is_postgres():
            q = """
            SELECT measured_at, axle, side, dual, zone, depth, unit, odometer, measured_by, notes
            FROM readings
            WHERE van_id=%s
            ORDER BY measured_at ASC, axle ASC, side ASC, dual ASC, zone ASC;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id),))
        else:
            q = """
            SELECT measured_at, axle, side, dual, zone, depth, unit, odometer, measured_by, notes
            FROM readings
            WHERE van_id=?
            ORDER BY measured_at ASC, axle ASC, side ASC, dual ASC, zone ASC;
            """
            return pd.read_sql_query(q, conn, params=(int(van_id),))

def all_latest_summary(active_only=True) -> pd.DataFrame:
    vans = list_vans(active_only=active_only)
    if vans.empty:
        return vans

    rows = []
    unit_default = get_setting("unit_default", "32nds")
    for _, v in vans.iterrows():
        latest = latest_by_tire(int(v["id"]))
        if latest.empty:
            rows.append({
                "van_id": int(v["id"]),
                "Van": v["name"],
                "Worst": None,
                "Worst tire(s)": "",
                "Last Checked": None,
                "Odometer": None,
                "Unit": unit_default
            })
            continue

        worst_val = float(latest["depth"].min())
        worst_rows = latest[latest["depth"] == worst_val]
        worst_tires = ", ".join([f"A{int(r.axle)}-{r.side}{'' if r.dual=='S' else r.dual} {zone_label(r.zone)[0]}" for r in worst_rows.itertuples()])
        last_checked = latest["measured_at"].max()
        odom = latest.sort_values("measured_at", ascending=False)["odometer"].iloc[0]
        unit = latest["unit"].iloc[0]

        rows.append({
            "van_id": int(v["id"]),
            "Van": v["name"],
            "Worst": worst_val,
            "Worst tire(s)": worst_tires,
            "Last Checked": last_checked,
            "Odometer": odom,
            "Unit": unit
        })

    df = pd.DataFrame(rows)

    # Trend vs previous check
    trends = []
    for _, r in df.iterrows():
        if pd.isna(r["Worst"]):
            trends.append(None)
            continue
        last2 = last_n_checks_min(int(r["van_id"]), 2)
        if len(last2) < 2:
            trends.append(None)
            continue
        d0 = float(last2.iloc[0]["min_depth"])
        d1 = float(last2.iloc[1]["min_depth"])
        trends.append(d0 - d1)
    df["Δ since prev"] = trends
    return df

# ---------------------------
# UI helpers
# ---------------------------
def fmt_depth(val, unit):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "—"
    if unit == "mm":
        return f"{val:.1f} mm"
    # 32nds
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val))}/32"
    return f"{val:.1f}/32"

def status_for(worst, low_limit, warn_limit):
    if worst is None or (isinstance(worst, float) and pd.isna(worst)):
        return ("No data", "nodata")
    if worst <= low_limit:
        return ("LOW", "low")
    if worst <= warn_limit:
        return ("Soon", "warn")
    return ("OK", "ok")

def inject_css():
    st.markdown(
        """
        <style>
          .block-container {padding-top: 1.25rem; padding-bottom: 2rem;}
          h1, h2, h3 {letter-spacing: -0.02em;}
          .tt-card {
            border: 1px solid rgba(49,51,63,.2);
            border-radius: 14px;
            padding: 14px 16px;
            background: rgba(255,255,255,0.02);
          }
          .tt-pill {
            display:inline-block;
            padding: 2px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 800;
            border: 1px solid rgba(49,51,63,.25);
          }
          .tt-pill.ok {background: rgba(0, 200, 100, .12);}
          .tt-pill.warn {background: rgba(255, 190, 0, .14);}
          .tt-pill.low {background: rgba(255, 65, 54, .12);}
          .tt-pill.nodata {background: rgba(180, 180, 180, .14);}
          .tt-muted {color: rgba(49,51,63,.72);}
          .tt-kpi {
            font-size: 28px;
            font-weight: 900;
            line-height: 1.05;
            margin-top: 2px;
          }
          .tt-kpi-label {font-size: 13px; font-weight: 750;}
          .tt-sub {font-size: 12px; color: rgba(49,51,63,.72);}
          .tt-help {font-size: 13px; color: rgba(49,51,63,.72);}
          .tt-grid {border-collapse: separate; border-spacing: 10px 10px;}
          .tt-grid td {vertical-align: top;}
        </style>
        """,
        unsafe_allow_html=True
    )

def kpi(col, label, value, sub=None):
    with col:
        st.markdown('<div class="tt-card">', unsafe_allow_html=True)
        st.markdown(f'<div class="tt-kpi-label">{label}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="tt-kpi">{value}</div>', unsafe_allow_html=True)
        if sub:
            st.markdown(f'<div class="tt-sub">{sub}</div>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)

def tire_label(axle, side, dual):
    if int(axle) == 1:
        return f"A1-{side}"
    return f"A{int(axle)}-{side}{dual}"

# ---------------------------
# Pages
# ---------------------------
def page_dashboard():
    st.title(f"{APP_TITLE} — Dashboard")

    low_limit = float(get_setting("low_limit", "4"))
    warn_buffer = float(get_setting("warn_buffer", "2"))
    unit_default = get_setting("unit_default", "32nds")
    warn_limit = low_limit + warn_buffer

    df = all_latest_summary(active_only=True)
    if df.empty:
        st.info("Add your first van in **Vans** to get started.")
        return

    df["Status"] = df["Worst"].apply(lambda w: status_for(w, low_limit, warn_limit)[0])

    total = len(df)
    low = (df["Status"] == "LOW").sum()
    soon = (df["Status"] == "Soon").sum()
    nodata = (df["Status"] == "No data").sum()

    c1, c2, c3, c4 = st.columns(4)
    kpi(c1, "Active vans", total, "In service")
    kpi(c2, "LOW", low, f"≤ {fmt_depth(low_limit, unit_default)}")
    kpi(c3, "Soon", soon, f"≤ {fmt_depth(warn_limit, unit_default)}")
    kpi(c4, "No data", nodata, "Never checked")

    left, right = st.columns([1, 1])
    with left:
        show = st.multiselect("Show status", ["LOW", "Soon", "OK", "No data"],
                             default=["LOW", "Soon", "OK", "No data"])
    with right:
        sort_by = st.selectbox("Sort by", ["Worst (ascending)", "Last Checked (descending)", "Van (A→Z)"], index=0)

    dff = df[df["Status"].isin(show)].copy()
    if sort_by == "Worst (ascending)":
        dff = dff.sort_values(["Worst"], ascending=True, na_position="last")
    elif sort_by == "Last Checked (descending)":
        dff = dff.sort_values(["Last Checked"], ascending=False, na_position="last")
    else:
        dff = dff.sort_values(["Van"], ascending=True)

    def status_class(s):
        return {"OK":"ok", "Soon":"warn", "LOW":"low", "No data":"nodata"}.get(s, "nodata")

    dff["Worst"] = dff.apply(lambda r: fmt_depth(r["Worst"], r["Unit"]), axis=1)
    dff["Δ since prev"] = dff["Δ since prev"].apply(lambda x: "—" if x is None or (isinstance(x,float) and pd.isna(x)) else (f"{x:+.1f}"))
    dff["Status"] = dff["Status"].apply(lambda s: f'<span class="tt-pill {status_class(s)}">{s}</span>')

    view = dff[["Status", "Van", "Worst", "Worst tire(s)", "Last Checked", "Odometer", "Δ since prev"]].rename(
        columns={"Last Checked":"Last checked"}
    )

    st.markdown("### At-a-glance")
    st.markdown('<div class="tt-help">Most urgent vans stay at the top. Use <b>Quick Entry</b> for speed.</div>', unsafe_allow_html=True)
    st.markdown(view.to_html(escape=False, index=False), unsafe_allow_html=True)

def page_quick_entry():
    st.title("Quick Entry")

    vans = list_vans(active_only=True)
    if vans.empty:
        st.info("Add a van first in **Vans**.")
        return

    axle_count = int(float(get_setting("axle_count", "2")))
    measure_mode = get_setting("measure_mode", "Center only")
    unit_default = get_setting("unit_default", "32nds")

    low_limit = float(get_setting("low_limit", "4"))
    warn_buffer = float(get_setting("warn_buffer", "2"))
    warn_limit = low_limit + warn_buffer

    positions = build_positions(axle_count)
    zones = zones_for(measure_mode)

    if "last_van_id" not in st.session_state:
        st.session_state["last_van_id"] = int(vans.iloc[0]["id"])

    van_map = {f"{r['name']}": int(r["id"]) for _, r in vans.iterrows()}
    name_by_id = {int(r["id"]): r["name"] for _, r in vans.iterrows()}

    colA, colB, colC = st.columns([2, 1, 1])
    with colA:
        van_name = st.selectbox("Van", list(van_map.keys()),
                                index=list(van_map.values()).index(st.session_state["last_van_id"]))
        van_id = van_map[van_name]
    with colB:
        unit = st.selectbox("Unit", ["32nds", "mm"], index=0 if unit_default=="32nds" else 1)
    with colC:
        dt = st.date_input("Date", value=date.today())

    m1, m2, m3 = st.columns([1, 1, 1])
    with m1:
        odometer = st.text_input("Odometer (optional)", value="")
    with m2:
        measured_by = st.text_input("Measured by (optional)", value="")
    with m3:
        notes = st.text_input("Notes (optional)", value="")

    st.markdown("#### Enter tread depths")
    st.caption(f"Low limit: {fmt_depth(low_limit, unit)} • Warning at: {fmt_depth(warn_limit, unit)} • Layout: {axle_count} axles, dually rear axles")

    # Prefill from latest
    latest = latest_by_tire(van_id)
    last_map = {}
    if not latest.empty:
        for r in latest.itertuples():
            key = (int(r.axle), str(r.side), str(r.dual), str(r.zone))
            last_map[key] = float(r.depth)

    step = 0.5 if unit == "32nds" else 0.1
    maxv = 20.0 if unit == "32nds" else 25.0

    # Create a compact grid: columns per axle group
    # We'll render axle sections stacked for clarity (still fast to enter).
    readings = []
    all_vals = []

    for axle in range(1, axle_count + 1):
        st.markdown(f"**Axle {axle}**" + (" (steer)" if axle == 1 else " (dually)"))
        axle_pos = [p for p in positions if p["axle"] == axle]

        # Build columns: for steer -> L and R; for dually -> LI LO RI RO
        col_labels = []
        if axle == 1:
            col_labels = ["L", "R"]
        else:
            col_labels = ["LI", "LO", "RI", "RO"]

        cols = st.columns(len(col_labels))
        for i, clab in enumerate(col_labels):
            with cols[i]:
                st.markdown(f"<div class='tt-muted'><b>{clab}</b></div>", unsafe_allow_html=True)
                # Map label to tire attributes
                if axle == 1:
                    side = clab
                    dual = "S"
                else:
                    side = "L" if clab.startswith("L") else "R"
                    dual = "I" if clab.endswith("I") else "O"

                for z in zones:
                    key = (axle, side, dual, z)
                    default_val = last_map.get(key, 0.0)
                    label = zone_label(z) if len(zones) > 1 else "Depth"
                    val = st.number_input(
                        label,
                        min_value=0.0,
                        max_value=maxv,
                        value=float(default_val),
                        step=step,
                        format="%.1f",
                        key=f"{van_id}-{axle}-{side}-{dual}-{z}"
                    )
                    readings.append({"axle": axle, "side": side, "dual": dual, "zone": z, "depth": val})
                    all_vals.append(val)

        st.divider()

    worst = min(all_vals) if all_vals else None
    s, cls = status_for(worst, low_limit, warn_limit)
    st.markdown(f"**Current worst:** {fmt_depth(worst, unit)}  •  <span class='tt-pill {cls}'>{s}</span>",
                unsafe_allow_html=True)

    a, b, c = st.columns([1.4, 1, 1])
    with a:
        save = st.button("✅ Save check", type="primary", use_container_width=True)
    with b:
        if st.button("⚙️ Change layout (axles / zones)", use_container_width=True):
            st.session_state["page"] = "Settings"
            st.rerun()
    with c:
        if st.button("↩︎ Back to dashboard", use_container_width=True):
            st.session_state["page"] = "Dashboard"
            st.rerun()

    if save:
        measured_at = datetime.combine(dt, datetime.now().time().replace(microsecond=0))
        add_check(van_id, measured_at, odometer if odometer.strip() else None, unit, measured_by, notes, readings)
        st.session_state["last_van_id"] = van_id
        st.success(f"Saved tread check for {name_by_id[van_id]}.")
        st.session_state["page"] = "Dashboard"
        st.rerun()

def page_vans():
    st.title("Vans")

    vans_all = list_vans(active_only=False)
    st.markdown("### Fleet")
    if vans_all.empty:
        st.info("No vans yet. Add one below.")
    else:
        view = vans_all.copy()
        view["active"] = view["active"].apply(lambda x: "Active" if (x is True or int(x)==1) else "Inactive")
        st.dataframe(view[["name", "plate", "vin", "active", "notes"]], use_container_width=True, hide_index=True)

    st.divider()
    st.markdown("### Add / edit")
    left, right = st.columns([1, 1])
    with left:
        mode = st.radio("Mode", ["Add new", "Edit existing"], horizontal=True)
    with right:
        if mode == "Edit existing" and not vans_all.empty:
            pick = st.selectbox("Select van", vans_all["name"].tolist())
            row = vans_all[vans_all["name"] == pick].iloc[0]
            van_id = int(row["id"])
        else:
            van_id = None

    if mode == "Edit existing" and van_id is not None:
        name = st.text_input("Name", value=row["name"])
        plate = st.text_input("Plate", value=(row["plate"] or ""))
        vin = st.text_input("VIN", value=(row["vin"] or ""))
        notes = st.text_area("Notes", value=(row["notes"] or ""), height=80)
        active = st.checkbox("Active", value=bool(row["active"] if isinstance(row["active"], bool) else int(row["active"])))
    else:
        name = st.text_input("Name", value="")
        plate = st.text_input("Plate", value="")
        vin = st.text_input("VIN", value="")
        notes = st.text_area("Notes", value="", height=80)
        active = st.checkbox("Active", value=True)

    a, b, c = st.columns([1, 1, 1])
    with a:
        if st.button("💾 Save", type="primary", use_container_width=True):
            if not name.strip():
                st.error("Name is required.")
            else:
                try:
                    upsert_van(name, vin, plate, notes, active, van_id=van_id)
                    st.success("Saved.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Save failed: {e}")
    with b:
        if mode == "Edit existing" and van_id is not None:
            if st.button("🗑️ Delete van + readings", use_container_width=True):
                delete_van(van_id)
                st.warning("Deleted.")
                st.rerun()
    with c:
        if st.button("➡️ Back to dashboard", use_container_width=True):
            st.session_state["page"] = "Dashboard"
            st.rerun()

def page_reports():
    st.title("Reports")

    vans = list_vans(active_only=False)
    if vans.empty:
        st.info("Add a van first in **Vans**.")
        return

    low_limit = float(get_setting("low_limit", "4"))
    warn_buffer = float(get_setting("warn_buffer", "2"))
    warn_limit = low_limit + warn_buffer

    van_name = st.selectbox("Van", vans["name"].tolist(), index=0)
    van_id = int(vans[vans["name"] == van_name].iloc[0]["id"])

    hist = history(van_id)
    if hist.empty:
        st.info("No readings for this van yet.")
        return

    # Normalize timestamps
    hist["measured_at"] = pd.to_datetime(hist["measured_at"])
    unit = hist["unit"].iloc[0]

    # Aggregate by check session: min depth across all tires+zones
    session = (hist.groupby("measured_at")["depth"].min().reset_index().sort_values("measured_at"))

    st.markdown("### Trend (worst tread by check)")
    fig = plt.figure()
    ax = fig.add_subplot(111)
    ax.plot(session["measured_at"], session["depth"], marker="o")
    ax.axhline(warn_limit, linestyle="--")
    ax.axhline(low_limit, linestyle="--")
    ax.set_ylabel("Tread depth (mm)" if unit == "mm" else "Tread depth (32nds)")
    ax.set_xlabel("Date")
    ax.grid(True, alpha=0.25)
    st.pyplot(fig, clear_figure=True)

    st.markdown("### Latest by tire/zone")
    latest = latest_by_tire(van_id)
    latest["measured_at"] = pd.to_datetime(latest["measured_at"])
    latest["Tire"] = latest.apply(lambda r: tire_label(r["axle"], r["side"], r["dual"]), axis=1)
    latest["Zone"] = latest["zone"].apply(zone_label)
    latest["Depth"] = latest.apply(lambda r: fmt_depth(r["depth"], r["unit"]), axis=1)
    latest_disp = latest.sort_values(["axle", "side", "dual", "zone"])
    latest_disp["measured_at"] = latest_disp["measured_at"].dt.strftime("%Y-%m-%d %H:%M")
    st.dataframe(latest_disp[["Tire", "Zone", "Depth", "measured_at", "odometer"]],
                 use_container_width=True, hide_index=True)

    st.markdown("### Full history")
    hist_disp = hist.copy()
    hist_disp["Tire"] = hist_disp.apply(lambda r: tire_label(r["axle"], r["side"], r["dual"]), axis=1)
    hist_disp["Zone"] = hist_disp["zone"].apply(zone_label)
    hist_disp["Depth"] = hist_disp.apply(lambda r: fmt_depth(r["depth"], r["unit"]), axis=1)
    hist_disp["measured_at"] = hist_disp["measured_at"].dt.strftime("%Y-%m-%d %H:%M")
    st.dataframe(hist_disp[["measured_at", "Tire", "Zone", "Depth", "odometer", "measured_by", "notes"]],
                 use_container_width=True, hide_index=True)

    st.download_button(
        "⬇️ Download CSV (this van)",
        data=hist.to_csv(index=False).encode("utf-8"),
        file_name=f"{van_name}_tread_history.csv",
        mime="text/csv",
        use_container_width=True
    )

def page_settings():
    st.title("Settings")

    col1, col2, col3 = st.columns(3)
    with col1:
        unit_default = st.selectbox("Default unit", ["32nds", "mm"],
                                    index=0 if get_setting("unit_default","32nds")=="32nds" else 1)
    with col2:
        axle_count = st.selectbox("Axles", [2, 3], index=0 if int(float(get_setting("axle_count","2")))==2 else 1)
    with col3:
        measure_mode = st.selectbox("Measurement zones", ["Center only", "Inner/Center/Outer"],
                                    index=0 if get_setting("measure_mode","Center only")=="Center only" else 1)

    col4, col5 = st.columns(2)
    with col4:
        low_limit = st.number_input("Low limit", min_value=0.0, max_value=20.0,
                                    value=float(get_setting("low_limit","4")), step=0.5)
    with col5:
        warn_buffer = st.number_input("Warning buffer", min_value=0.0, max_value=20.0,
                                      value=float(get_setting("warn_buffer","2")), step=0.5)

    st.caption("Example: low 4/32 + buffer 2/32 → 'Soon' at 6/32.")
    st.caption("Dually layout is assumed on axles 2+ (LI/LO/RI/RO).")

    st.divider()
    st.markdown("### Storage")
    if is_postgres():
        st.success("Using Postgres (DATABASE_URL set). Good for Supabase / multi-device use.")
    else:
        st.info("Using local SQLite (tread_tracker.db). Fast and offline.")

    if st.button("💾 Save settings", type="primary"):
        set_setting("unit_default", unit_default)
        set_setting("axle_count", str(axle_count))
        set_setting("measure_mode", measure_mode)
        set_setting("low_limit", str(low_limit))
        set_setting("warn_buffer", str(warn_buffer))
        st.success("Saved.")

def page_howto():
    st.title("How to run this app (no web junk)")

    st.markdown("""
**This is a native Python app (Streamlit).**  
No HTML files. No hosting required unless you want it.

### Option A — Run locally (SQLite)
1. Unzip the project folder.
2. Open Terminal (Mac) or PowerShell (Windows) **in that folder**.
3. Run:
```bash
python -m venv .venv
# Mac/Linux:
source .venv/bin/activate
# Windows:
# .venv\\Scripts\\activate

pip install -r requirements.txt
streamlit run app.py
```

### Option B — Run with Supabase (Postgres)
1. Create a Supabase project.
2. Copy the **Postgres connection string** (Supabase → Project Settings → Database).
3. Set an environment variable named `DATABASE_URL` to that connection string.
4. Run the same commands as above.

When `DATABASE_URL` is set, the app automatically uses Postgres instead of SQLite.
""")

# ---------------------------
# App shell
# ---------------------------
def main():
    st.set_page_config(page_title=APP_TITLE, page_icon="🚐", layout="wide")
    init_db()
    inject_css()

    pages = ["Dashboard", "Quick Entry", "Vans", "Reports", "Settings", "How to run"]
    if "page" not in st.session_state:
        st.session_state["page"] = "Dashboard"

    with st.sidebar:
        st.markdown(f"## 🚐 {APP_TITLE}")
        st.markdown("<div class='tt-muted'>Dually-ready • optional 3rd axle • optional 3-zone readings</div>", unsafe_allow_html=True)
        st.divider()
        choice = st.radio("Navigate", pages, index=pages.index(st.session_state["page"]))
        st.session_state["page"] = choice
        st.divider()
        low_limit = float(get_setting("low_limit", "4"))
        warn_buffer = float(get_setting("warn_buffer", "2"))
        unit_default = get_setting("unit_default", "32nds")
        warn_limit = low_limit + warn_buffer
        st.markdown("**Limits**")
        st.write(f"Low: {fmt_depth(low_limit, unit_default)}")
        st.write(f"Warn: {fmt_depth(warn_limit, unit_default)}")
        st.markdown("**Layout**")
        st.write(f"Axles: {get_setting('axle_count','2')}")
        st.write(f"Zones: {get_setting('measure_mode','Center only')}")

    page = st.session_state["page"]
    if page == "Dashboard":
        page_dashboard()
    elif page == "Quick Entry":
        page_quick_entry()
    elif page == "Vans":
        page_vans()
    elif page == "Reports":
        page_reports()
    elif page == "Settings":
        page_settings()
    else:
        page_howto()

if __name__ == "__main__":
    main()
