"""Who is using the app. The login is kept in a cookie, so that a reload doesn't lose it."""

import json
from collections.abc import Callable
from typing import cast
from urllib.parse import quote, unquote

import streamlit as st

from censei.api.schemas import Token
from ui.client import Api, ApiError

COOKIE = "censei_login"
DAYS = 14


def current() -> Token | None:
    if "login" not in st.session_state:
        saved = unquote(st.context.cookies.get(COOKIE, ""))
        token, _, email = saved.partition("|")
        st.session_state.login = Token(token=token, email=email) if token and email else None
    return cast(Token | None, st.session_state.login)


def keep(login: Token | None) -> None:
    """Saves the cookie, or clears it. Streamlit can only read cookies, so the browser sets it."""
    value = quote(f"{login.token}|{login.email}") if login else ""
    age = DAYS * 24 * 60 * 60 if login else 0
    cookie = f"{COOKIE}={value}; Path=/; Max-Age={age}; SameSite=Strict"
    code = json.dumps(cookie)
    st.html(
        f"<script>document.cookie = {code} + (location.protocol === 'https:' ? '; Secure' : '')"
        "</script>",
        unsafe_allow_javascript=True,
    )


def forget(message: str | None = None) -> None:
    st.session_state.login = None
    st.session_state.notice = message
    st.query_params.clear()


def welcome(api: Api) -> None:
    """The first screen. One click is enough to start."""
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.title("Censei", anchor=False)
        st.markdown(
            "Ask about the 2011 census reports of **Karnataka**, **Madhya Pradesh** and "
            "**Odisha**. Every figure comes with the page it was printed on."
        )
        if notice := st.session_state.pop("notice", None):
            st.info(notice)
        if st.button("Try it now", type="primary", icon=":material/arrow_forward:"):
            _enter(api.demo)
        st.caption("Uses a shared demo account. Others can see what is asked there.")
        with st.expander("Use your own account, to keep your chats private"):
            action = st.segmented_control(
                "Account", ["Log in", "Sign up"], default="Log in", label_visibility="collapsed"
            )
            with st.form("account", border=False):
                email = st.text_input("Email", autocomplete="email")
                password = st.text_input("Password", type="password")
                if st.form_submit_button(action or "Log in"):
                    enter = api.register if action == "Sign up" else api.login
                    _enter(lambda: enter(email, password))


def _enter(ask: Callable[[], Token]) -> None:
    try:
        st.session_state.login = ask()
    except ApiError as error:
        st.error(str(error))
    else:
        st.rerun()
