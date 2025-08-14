# app.py
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, date
from typing import Optional, List, Callable

import pandas as pd
import streamlit as st

# =================== Config básica ===================
APP_TITLE = "Central de Chamados — Rastreador Leve"
st.set_page_config(page_title=APP_TITLE, page_icon="☎️", layout="wide")

# ====== Arrastar-e-soltar (opcional) ======
HAS_DND = False
try:
    # pip install streamlit-sortables
    from streamlit_sortables import sort_items  # usa lista de dicts {"header","items":[str,...]}
    HAS_DND = True
except Exception:
    HAS_DND = False

DB_PATH = "calls.db"

# Mantemos status internos em EN (compatibilidade)
STATUSES = [
    "Analysing",               # Analisando
    "Executing",               # Executando
    "Need to set approver",    # Definir aprovador
    "Concluded",               # Concluído
]
PRIORITIES = ["Baixa", "Normal", "Alta", "Urgente"]

# =================== Banco de dados ===================
def get_conn():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

def init_db():
    with closing(get_conn()) as conn, conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            caller TEXT,
            due_date TEXT,
            priority TEXT,
            status TEXT NOT NULL,
            flag_doubt INTEGER DEFAULT 0,
            flag_ask_help INTEGER DEFAULT 0,
            approver TEXT,
            attachments TEXT,
            tags TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            concluded_at TEXT
        )
        """)
        # normaliza prioridades antigas para PT-BR
        conn.execute("""
        UPDATE calls
           SET priority = CASE LOWER(priority)
                WHEN 'low' THEN 'Baixa'
                WHEN 'normal' THEN 'Normal'
                WHEN 'high' THEN 'Alta'
                WHEN 'urgent' THEN 'Urgente'
                ELSE priority END
        """)
    purge_concluded_older_than(days=7)

def purge_concluded_older_than(days: int = 7):
    cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
    with closing(get_conn()) as conn, conn:
        conn.execute(
            "DELETE FROM calls WHERE status = ? AND concluded_at IS NOT NULL AND concluded_at < ?",
            ("Concluded", cutoff),
        )

def fetch_all(filters: dict = None) -> pd.DataFrame:
    q = "SELECT * FROM calls"
    params = []
    if filters:
        clauses = []
        if "status" in filters and filters["status"]:
            clauses.append("status = ?")
            params.append(filters["status"])
        if "search" in filters and filters["search"]:
            s = f"%{filters['search']}%"
            clauses.append("(title LIKE ? OR description LIKE ? OR caller LIKE ? OR tags LIKE ?)")
            params.extend([s, s, s, s])
        if "needs_attention" in filters and filters["needs_attention"]:
            clauses.append("((flag_doubt = 1) OR (flag_ask_help = 1))")
        if "overdue" in filters and filters["overdue"]:
            clauses.append("(due_date IS NOT NULL AND due_date <> '' AND DATE(due_date) < DATE('now'))")
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
    q += (" ORDER BY CASE status "
          "WHEN 'Analysing' THEN 1 WHEN 'Executing' THEN 2 WHEN 'Need to set approver' THEN 3 WHEN 'Concluded' THEN 4 ELSE 5 END,"
          " due_date IS NULL, due_date")
    with closing(get_conn()) as conn:
        df = pd.read_sql_query(q, conn, params=params)
    return df

def insert_call(payload: dict) -> int:
    now = datetime.utcnow().isoformat()
    with closing(get_conn()) as conn, conn:
        cur = conn.execute("""
            INSERT INTO calls (title, description, caller, due_date, priority, status,
                               flag_doubt, flag_ask_help, approver, attachments, tags,
                               created_at, updated_at, concluded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            payload.get("title"),
            payload.get("description",""),
            payload.get("caller",""),
            payload.get("due_date") or "",
            payload.get("priority","Normal"),
            payload.get("status","Analysing"),
            1 if payload.get("flag_attention") else 0,    # unificado
            1 if payload.get("flag_attention") else 0,
            payload.get("approver",""),
            ",".join(payload.get("attachments",[])) if payload.get("attachments") else "",
            ",".join(payload.get("tags",[])) if payload.get("tags") else "",
            now, now,
            now if payload.get("status") == "Concluded" else None
        ))
        return cur.lastrowid

def update_call(call_id: int, updates: dict):
    now = datetime.utcnow().isoformat()
    set_concluded = "Concluded" == updates.get("status")
    fields = ["title","description","caller","due_date","priority","status",
              "approver","attachments","tags"]
    parts, params = [], []
    for f in fields:
        if f in updates:
            if f in ("attachments","tags") and isinstance(updates[f], list):
                parts.append(f"{f} = ?")
                params.append(",".join(updates[f]))
            else:
                parts.append(f"{f} = ?")
                params.append(updates[f] if updates[f] is not None else "")
    if "flag_attention" in updates:
        parts.append("flag_doubt = ?")
        params.append(1 if updates["flag_attention"] else 0)
        parts.append("flag_ask_help = ?")
        params.append(1 if updates["flag_attention"] else 0)

    if set_concluded:
        parts.append("concluded_at = ?")
        params.append(now)
    elif "status" in updates and updates.get("status") != "Concluded":
        parts.append("concluded_at = ?")
        params.append(None)

    parts.append("updated_at = ?")
    params.append(now)
    params.append(call_id)

    with closing(get_conn()) as conn, conn:
        conn.execute(f"UPDATE calls SET {', '.join(parts)} WHERE id = ?", params)

def delete_call(call_id: int):
    with closing(get_conn()) as conn, conn:
        conn.execute("DELETE FROM calls WHERE id = ?", (call_id,))

# =================== Helpers de UI ===================
def tag_str_to_list(s: str) -> List[str]:
    return [t.strip() for t in s.split(",") if t.strip()] if s else []

def list_to_csv(lst: Optional[List[str]]) -> str:
    return ", ".join(lst or [])

def status_label_pt(status_en: str) -> str:
    return {
        "Analysing": "Analisando",
        "Executing": "Executando",
        "Need to set approver": "Definir aprovador",
        "Concluded": "Concluído",
    }.get(status_en, status_en)

# ---------- Flash message (banner de feedback) ----------
def flash(msg: str, kind: str = "success"):
    """
    Guarda uma mensagem para exibir no próximo ciclo.
    kind: success | info | warning | error
    """
    st.session_state["_flash"] = {"msg": msg, "kind": kind}

def render_flash():
    data = st.session_state.pop("_flash", None)
    if not data:
        return
    kind = data.get("kind", "success")
    msg  = data.get("msg", "")
    if   kind == "success": st.success(msg, icon="✅")
    elif kind == "warning": st.warning(msg, icon="⚠️")
    elif kind == "error":   st.error(msg,   icon="🛑")
    else:                   st.info(msg,    icon="ℹ️")


def df_for_table(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    work = df.copy()
    work["atenção"] = (work.get("flag_doubt", 0).astype(int) == 1) | (work.get("flag_ask_help", 0).astype(int) == 1)
    work["status_pt"] = work["status"].map(status_label_pt)
    show = work[["title","status_pt","priority","due_date","caller","approver","atenção","tags"]].rename(columns={
        "title": "título",
        "status_pt": "status",
        "priority": "prioridade",
        "due_date": "entrega",
        "caller": "solicitante",
        "approver": "aprovador",
    })
    return show

def is_overdue_2plus(due_date_str: str) -> bool:
    """True se há data e ela está 2+ dias no passado."""
    try:
        if not due_date_str:
            return False
        dt = pd.to_datetime(due_date_str, errors="coerce")
        if pd.isna(dt):
            return False
        return (date.today() - dt.date()).days >= 2
    except Exception:
        return False

# --- helper para deduplicar chaves de widgets no ciclo atual ---
def unique_widget_key(base: str) -> str:
    """
    Gera uma chave única a partir de 'base' no ciclo atual.
    Evita StreamlitDuplicateElementKey quando o mesmo card é renderizado duas vezes.
    """
    store = st.session_state.setdefault("_keydedup", {})
    count = store.get(base, 0)
    new_key = base if count == 0 else f"{base}__{count}"
    store[base] = count + 1
    return new_key

def make_on_change_update_attention(call_id: int, state_key: str) -> Callable[[], None]:
    def _cb():
        val = bool(st.session_state.get(state_key))
        update_call(call_id, {"flag_attention": val})
        # Flag para rerun no próximo ciclo (callbacks não devem chamar rerun direto)
        st.session_state["_refresh_after_cb"] = True
    return _cb

# CSS para espaçamento, badges e ícones
st.markdown("""
<style>
.small-muted { color:#aaa; font-size:0.9rem; }
.kpi { white-space:nowrap; }
.stButton > button { padding:0.42rem 0.66rem; }
.card { margin-bottom: 0.75rem; }
.btnrow .stButton>button { width: 3rem; } /* botões pequenos por ícone */
.badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:0.72rem; }
.badge-red { background:#b91c1c; color:#fff; }
.title-row { display:flex; align-items:center; gap:.5rem; }
.title-row .spacer { flex:1; }
</style>
""", unsafe_allow_html=True)

def render_card(row: pd.Series, key_ns: str):
    overdue = is_overdue_2plus(str(row.get("due_date") or ""))
    precisa = (int(row.get("flag_doubt", 0)) == 1) or (int(row.get("flag_ask_help", 0)) == 1)

    # Base de chaves por card (não repete o id em cada widget)
    base_key = f"{key_ns}_{int(row['id'])}"
    att_key  = unique_widget_key(f"{base_key}_att")
    move_key = unique_widget_key(f"{base_key}_move")
    upd_key  = unique_widget_key(f"{base_key}_upd")
    edit_key = unique_widget_key(f"{base_key}_edit")
    del_key  = unique_widget_key(f"{base_key}_del")

    with st.container(border=True):
        # ===== Título (sem ID) + badge + checkbox/flag no canto direito =====
        badge_html = '<span class="badge badge-red">ATRASADO</span>' if overdue else ''
        top_l, top_r = st.columns([0.86, 0.14])

        with top_l:
            st.markdown(
                f"<div class='title-row'><strong>{row['title']}</strong>"
                f"<span class='spacer'></span>{badge_html}</div>",
                unsafe_allow_html=True
            )

        with top_r:
            # Checkbox e bandeira lado a lado
            cflag1, cflag2 = st.columns([0.55, 0.45])
            with cflag1:
                st.checkbox(
                    label="Atenção",               # label não-vazio p/ acessibilidade
                    label_visibility="collapsed",  # escondido visualmente
                    value=precisa,
                    key=att_key,
                    on_change=make_on_change_update_attention(int(row["id"]), att_key),
                    help="Marcar como precisa de atenção (dúvida/ajuda)"
                )
            with cflag2:
                st.markdown(
                    "<div style='font-size:18px; text-align:left; margin-top:6px;'>🚩</div>",
                    unsafe_allow_html=True
                )

        # ===== Descrição =====
        if row.get("description"):
            st.caption(row["description"])

        # ===== Infos, cada uma em sua própria linha =====
        st.markdown(f"📞 **Solicitante:** {row.get('caller') or '—'}")
        ent_label = row.get('due_date') or '—'
        st.markdown(f"📅 **Entrega:** {ent_label}")
        st.markdown(f"⭐ **Prioridade:** {row.get('priority') or 'Normal'}")
        st.markdown(f"👤 **Aprovador:** {row.get('approver') or '—'}")

        # ===== Select sozinho na linha =====
        new_status = st.selectbox(
            "Alterar status",
            STATUSES,
            index=STATUSES.index(row["status"]),
            key=move_key,
            format_func=lambda s: status_label_pt(s)
        )

        # ===== Ações (ícones) =====
        a1, a2, a3 = st.columns([1, 1, 1])
        spacer_left, a1, spacer_mid1, a2, spacer_mid2, a3, spacer_right = st.columns(
            [0.5, 1, 0.5, 1, 0.5, 1, 0.5]
        )

        with a1:
            if st.button("🔁", key=upd_key, help="Atualizar status"):
                update_call(int(row["id"]), {"status": new_status})
                st.rerun()  # rerun imediato (não é callback)

        with a2:
            if st.button("✏️", key=edit_key, help="Editar"):
                st.session_state["edit_id"] = int(row["id"])
                st.rerun()

        with a3:
            confirm_key = f"{base_key}_confirm_del"
            if st.session_state.get(confirm_key, False):
                st.warning("?")
                c_ok, c_cancel = st.columns(2)
                with c_ok:
                    if st.button("✅", key=unique_widget_key(f"{base_key}_del_yes")):
                        delete_call(int(row["id"]))
                        flash("Chamado excluído.", "success")
                        st.rerun()
                with c_cancel:
                    if st.button("❌", key=unique_widget_key(f"{base_key}_del_no")):
                        st.session_state.pop(confirm_key, None)
                        st.rerun()
            else:
                if st.button("🗑️", key=del_key, type="secondary", help="Excluir"):
                    st.session_state[confirm_key] = True
                    st.rerun()



def sidebar_form():
    st.header("Adicionar / Editar")
    edit_id = st.session_state.get("edit_id")
    defaults = {}
    if edit_id:
        df = fetch_all()
        row = df[df["id"] == edit_id]
        if not row.empty:
            r = row.iloc[0]
            defaults = r.to_dict()
            defaults["attachments"] = list(filter(None, (r.get("attachments") or "").split(",")))
            defaults["tags"] = list(filter(None, (r.get("tags") or "").split(",")))

    # --- token de reset para limpar os campos (incrementamos ao salvar/cancelar)
    reset = st.session_state.setdefault("form_reset_token", 0)

    # ---- inputs com keys baseadas no token (garante "widgets novos" após salvar) ----
    title = st.text_input("Título", value=defaults.get("title",""), key=f"f_title_{reset}")
    description = st.text_area("Descrição", value=defaults.get("description",""), key=f"f_desc_{reset}")
    caller = st.text_input("Solicitante", value=defaults.get("caller",""), key=f"f_caller_{reset}")

    due_date_enabled = st.checkbox("Definir data de entrega", value=bool(defaults.get("due_date")), key=f"f_due_enabled_{reset}")
    due_date = None
    if due_date_enabled:
        default_date = pd.to_datetime(defaults.get("due_date")).date() if defaults.get("due_date") else date.today()
        due_date = st.date_input("Data de entrega", value=default_date, key=f"f_due_{reset}")
    due_date_str = due_date.isoformat() if due_date else ""

    priority = st.selectbox(
        "Prioridade", PRIORITIES,
        index=PRIORITIES.index(defaults.get("priority","Normal")) if defaults.get("priority") in PRIORITIES else 1,
        key=f"f_priority_{reset}"
    )

    status = st.selectbox(
        "Status",
        [f"{status_label_pt(s)} ({s})" for s in STATUSES],
        index=STATUSES.index(defaults.get("status","Analysing")),
        key=f"f_status_{reset}"
    )
    status_value = STATUSES[[f"{status_label_pt(s)} ({s})" for s in STATUSES].index(status)]

    flag_attention = st.checkbox(
        "Precisa de atenção (dúvida/ajuda)",
        value=bool((defaults.get("flag_doubt",0)) or (defaults.get("flag_ask_help",0))),
        key=f"f_attention_{reset}"
    )

    approver = st.text_input("Aprovador (opcional)", value=defaults.get("approver",""), key=f"f_approver_{reset}")
    attachments = st.text_area("Anexos (URLs separadas por vírgula)", value=list_to_csv(defaults.get("attachments")), key=f"f_attachments_{reset}")
    tags = st.text_input("Tags (separadas por vírgula)", value=list_to_csv(defaults.get("tags")), key=f"f_tags_{reset}")

    def _flash(msg: str):
        try:
            st.toast(msg)
        except Exception:
            st.success(msg)

    def _clear_form_keys():
        for k in ["f_title","f_desc","f_caller","f_due_enabled","f_due","f_priority","f_status",
                  "f_attention","f_approver","f_attachments","f_tags"]:
            st.session_state.pop(k, None)

    cta_col1, cta_col2 = st.columns(2)
    with cta_col1:
        if st.button("Salvar", key=f"f_save_{reset}"):
            if not title.strip():
                st.error("Título é obrigatório.")
                st.stop()
            payload = {
                "title": title.strip(),
                "description": description.strip(),
                "caller": caller.strip(),
                "due_date": due_date_str,
                "priority": priority,
                "status": status_value,
                "flag_attention": flag_attention,
                "approver": approver.strip(),
                "attachments": tag_str_to_list(attachments),
                "tags": tag_str_to_list(tags),
            }
            if edit_id:
                update_call(edit_id, payload)
                st.session_state["edit_id"] = None
            else:
                insert_call(payload)

            # MOSTRA BANNER + LIMPA CAMPOS (incrementa token)
            flash("Chamado salvo.", kind="success")
            st.session_state["form_reset_token"] = reset + 1
            st.rerun()

    with cta_col2:
        if edit_id and st.button("Cancelar", key=f"f_cancel_{reset}"):
            st.session_state["edit_id"] = None
            # limpa os campos (novo token) e reroda
            st.session_state["form_reset_token"] = reset + 1
            st.rerun()

# =================== Abas / Páginas ===================
def render_board():
    st.subheader("Quadro")

    if HAS_DND:
        st.caption("Arraste o cartão entre as colunas para mudar o status.")
        df = fetch_all()

        # NOVA API: lista de dicts com "header" e "items" (itens são STRINGS)
        containers = []
        for s in STATUSES:
            rows = df[df["status"] == s][["id", "title"]].astype({"id": int})
            items = [f"#{rid} — {ttl}" for rid, ttl in rows.to_numpy()]
            containers.append({"header": status_label_pt(s), "items": items})

        moved = None
        used_dict_style = False
        try:
            moved = sort_items(
                containers,
                multi_containers=True,
                direction="horizontal",
                key="kanban"
            )
            used_dict_style = isinstance(moved, list) and all(isinstance(x, dict) and "items" in x for x in moved)
        except Exception:
            # FALLBACK API ANTIGA: lista de listas (strings)
            lists_orig = [c["items"] for c in containers]
            moved = sort_items(
                lists_orig,
                multi_containers=True,
                direction="horizontal",
                key="kanban_legacy"
            )
            used_dict_style = False

        # Normaliza para lista de listas de IDs (strings)
        def extract_id(token: str) -> str:
            token = str(token).lstrip("#").strip()
            return token.split("—", 1)[0].strip()

        if used_dict_style:
            moved_ids = [[extract_id(t) for t in c.get("items", [])] for c in moved]
            orig_ids  = [[extract_id(t) for t in c.get("items", [])] for c in containers]
        else:
            moved_ids = [[extract_id(t) for t in col] for col in moved]
            orig_ids  = [[extract_id(t) for t in c["items"]] for c in containers]  # <<< sem generator (estável)

        # Atualiza quem mudou de coluna
        if moved_ids != orig_ids:
            current = {int(row["id"]): row["status"] for _, row in df.iterrows()}
            for idx_col, ids in enumerate(moved_ids):
                target_status = STATUSES[idx_col]
                for sid in ids:
                    if not sid:
                        continue
                    cid = int(sid)
                    if current.get(cid) != target_status:
                        update_call(cid, {"status": target_status})
            st.rerun()

        # Cabeçalhos das colunas (abaixo do componente) + cartões
        header_row = st.columns(len(STATUSES))
        for i, s in enumerate(STATUSES):
            with header_row[i]:
                st.markdown(f"### {status_label_pt(s)}")

        cols = st.columns(len(STATUSES))
        for i, status in enumerate(STATUSES):
            with cols[i]:
                col_df = df[df["status"] == status]
                if col_df.empty:
                    st.caption("Sem itens")
                for _, row in col_df.iterrows():
                    # key_ns NÃO inclui o id (evita colisão); id é usado internamente no card
                    render_card(row, key_ns=f"board_{status}")
    else:
        st.caption("Para ativar arrastar e soltar: `pip install streamlit-sortables`.")
        header_row = st.columns(len(STATUSES))
        for i, s in enumerate(STATUSES):
            with header_row[i]:
                st.markdown(f"### {status_label_pt(s)}")

        cols = st.columns(len(STATUSES))
        df = fetch_all()
        for i, status in enumerate(STATUSES):
            with cols[i]:
                col_df = df[df["status"] == status]
                if col_df.empty:
                    st.caption("Sem itens")
                for _, row in col_df.iterrows():
                    render_card(row, key_ns=f"board_{status}")

def render_lists():
    st.subheader("Listas Rápidas")

    df = fetch_all()

    # Datas como Timestamp (evita comparações inválidas)
    hoje_ts = pd.Timestamp(date.today())
    # Semana corrente: segunda (weekday=0) até domingo
    inicio_semana_ts = hoje_ts - pd.Timedelta(days=hoje_ts.weekday())
    fim_semana_ts = inicio_semana_ts + pd.Timedelta(days=6)

    # due_date como Timestamp
    due_ts = pd.to_datetime(df["due_date"], errors="coerce")

    q1, q2, q3 = st.columns(3)

    # ---- 1) Precisa de atenção (qualquer status) ----
    with q1:
        st.markdown("#### Precisa de atenção")
        att_mask = (df.get("flag_doubt", 0).astype(int) == 1) | (df.get("flag_ask_help", 0).astype(int) == 1)
        att_df = df[att_mask.fillna(False)]
        if att_df.empty:
            st.caption("Sem itens")
        else:
            for _, r in att_df.iterrows():
                render_card(r, key_ns="att")

    # ---- 2) Entregas desta semana (pendentes) ----
    with q2:
        st.markdown("#### Entregas desta semana (pendentes)")
        semana_mask = due_ts.between(inicio_semana_ts.normalize(), fim_semana_ts.normalize()) & (df["status"] != "Concluded")
        semana_df = df[semana_mask.fillna(False)].sort_values("due_date", na_position="last")
        if semana_df.empty:
            st.caption("Sem itens")
        else:
            for _, r in semana_df.iterrows():
                render_card(r, key_ns="week")

    # ---- 3) Atrasados (pendentes) ----
    with q3:
        st.markdown("#### Atrasados")
        atraso_mask = (due_ts < hoje_ts) & (df["status"] != "Concluded")
        atraso_df = df[atraso_mask.fillna(False)].sort_values("due_date", na_position="last")
        if atraso_df.empty:
            st.caption("Sem itens")
        else:
            for _, r in atraso_df.iterrows():
                render_card(r, key_ns="over")

def render_metrics():
    st.subheader("Métricas")
    df = fetch_all()
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        st.metric("Total", len(df))
    with c2:
        st.metric("Analisando", int((df["status"] == "Analysing").sum()))
    with c3:
        st.metric("Executando", int((df["status"] == "Executing").sum()))
    with c4:
        st.metric("Definir aprovador", int((df["status"] == "Need to set approver").sum()))
    with c5:
        att = int(((df.get("flag_doubt",0).astype(int) == 1) | (df.get("flag_ask_help",0).astype(int) == 1)).sum())
        st.metric("Com atenção", att)
    st.divider()
    st.caption("Por prioridade")
    if not df.empty and "priority" in df:
        st.bar_chart(df["priority"].value_counts())

def render_table_tools():
    st.subheader("Tabela & Ações em Lote")
    search = st.text_input("Busca (título/descrição/solicitante/tags)")
    status_filter_label = st.selectbox("Filtrar por status", ["(todos)"] + [status_label_pt(s) for s in STATUSES])
    status_filter = None
    if status_filter_label != "(todos)":
        inv = {status_label_pt(s): s for s in STATUSES}
        status_filter = inv[status_filter_label]

    df = fetch_all({"search": search.strip(), "status": status_filter})
    show = df_for_table(df)
    st.dataframe(show, use_container_width=True, height=360, hide_index=True)  # sem índice e sem ID

    st.markdown("**Mover em lote por IDs**")
    ids_raw = st.text_input("IDs (separados por vírgula)")
    target_label = st.selectbox("Mover selecionados para", [status_label_pt(s) for s in STATUSES], index=1)
    target_status = STATUSES[[status_label_pt(s) for s in STATUSES].index(target_label)]
    if st.button("Aplicar"):
        ids = [int(x) for x in ids_raw.split(",") if x.strip().isdigit()]
        for cid in ids:
            update_call(cid, {"status": target_status})
        if ids:
            st.success(f"Movidos {len(ids)} item(s).")
            st.rerun()
        else:
            st.warning("Nenhum ID válido informado.")

def render_settings():
    st.subheader("Configurações & Utilitários")
    if st.button("Apagar concluídos com mais de 7 dias"):
        purge_concluded_older_than(7)
        st.success("Purgado.")
        st.rerun()

    st.markdown("### Exportar")
    df = fetch_all()
    export_df = df.copy()
    export_df["attention"] = (export_df.get("flag_doubt",0).astype(int) == 1) | (export_df.get("flag_ask_help",0).astype(int) == 1)
    st.download_button("Baixar CSV", export_df.to_csv(index=False).encode("utf-8"),
                       file_name="chamados_export.csv", mime="text/csv")

    st.markdown("### Importar (CSV exportado por este app ou legado)")
    up = st.file_uploader("Selecione o CSV", type=["csv"])
    if up is not None:
        try:
            data = pd.read_csv(up)
            lower_cols = {c.lower(): c for c in data.columns}
            if "title" not in lower_cols or "status" not in lower_cols:
                st.error("O CSV deve conter ao menos as colunas 'title' e 'status'.")
            else:
                norm = pd.DataFrame()
                for col in ["title","description","caller","due_date","priority","status",
                            "attention","flag_doubt","flag_ask_help","approver","attachments","tags"]:
                    src = lower_cols.get(col, None)
                    norm[col] = data[src] if src else ""

                for _, r in norm.iterrows():
                    flag_att = False
                    if "attention" in norm.columns and str(r.get("attention","")).strip() != "":
                        val = str(r.get("attention")).strip().lower()
                        flag_att = val in ("1","true","t","yes","y","sim","s")
                    else:
                        d = int(str(r.get("flag_doubt") or 0))
                        h = int(str(r.get("flag_ask_help") or 0))
                        flag_att = bool(d or h)

                    payload = {
                        "title": str(r.get("title","")),
                        "description": str(r.get("description","")),
                        "caller": str(r.get("caller","")),
                        "due_date": str(r.get("due_date","")),
                        "priority": str(r.get("priority","")) or "Normal",
                        "status": str(r.get("status","Analysing")),
                        "flag_attention": flag_att,
                        "approver": str(r.get("approver","")),
                        "attachments": tag_str_to_list(str(r.get("attachments",""))),
                        "tags": tag_str_to_list(str(r.get("tags",""))),
                    }
                    insert_call(payload)
                st.success(f"Importadas {len(norm)} linhas.")
                st.rerun()
        except Exception as e:
            st.exception(e)

# =================== App ===================
init_db()
# Reset do deduplicador de chaves a cada ciclo
st.session_state["_keydedup"] = {}

# Se algum callback marcou refresh, força um novo ciclo agora
if st.session_state.pop("_refresh_after_cb", False):
    st.rerun()

st.title(APP_TITLE)
render_flash()
st.caption("Acompanhe chamados por etapas claras, destaque dúvidas/pedidos de ajuda e limpe itens concluídos semanalmente.")

with st.sidebar:
    sidebar_form()

tab_board, tab_lists, tab_metrics, tab_table, tab_settings = st.tabs(
    ["📋 Quadro", "🧭 Listas", "📈 Métricas", "🧰 Tabela & Lote", "⚙️ Configurações"]
)
with tab_board:   render_board()
with tab_lists:   render_lists()
with tab_metrics: render_metrics()
with tab_table:   render_table_tools()
with tab_settings:render_settings()
