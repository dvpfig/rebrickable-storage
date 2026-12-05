# ui/feedback.py
"""
Small UI feedback helpers.

``st.success`` followed by ``st.rerun()`` loses the message because the rerun
starts from a blank page. ``flash`` stores the message in the session and
``show_flashes`` (called once per run from app.py) shows it as a toast after
the rerun, so the user always sees the result of an action.
"""
import streamlit as st

_DEFAULT_ICONS = {"success": "✅", "info": "ℹ️", "warning": "⚠️", "error": "❌"}


def flash(message: str, kind: str = "success", icon: str = None) -> None:
    """Queue a toast to be shown on the next run (survives st.rerun)."""
    st.session_state.setdefault("_flash_messages", []).append(
        (kind, message, icon or _DEFAULT_ICONS.get(kind, "ℹ️"))
    )


def show_flashes() -> None:
    """Show (and clear) queued flash messages as toasts."""
    messages = st.session_state.pop("_flash_messages", None)
    if not messages:
        return
    for kind, message, icon in messages:
        duration = "long" if kind in ("warning", "error") else "short"
        try:
            st.toast(message, icon=icon, duration=duration)
        except TypeError:  # older Streamlit without duration=
            st.toast(message, icon=icon)
