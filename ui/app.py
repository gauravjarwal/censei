"""Run with: python -m streamlit run ui/app.py"""

import os

import httpx2
import streamlit as st

from censei.api.schemas import DocumentOut, SessionDetail, Token
from ui import account, chat
from ui.client import Api, ApiDownError, ApiError, LoggedOutError, connect

# Streamlit's own stop button only stops the page, not the answer. Ours stops the answer.
STYLE = """<style>
[data-testid='stStatusWidget'] {display: none}
[data-testid='stSidebar'] button[kind='tertiary'] {justify-content: flex-start; text-align: left}
</style>"""
API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")


@st.cache_resource
def connection(url: str) -> httpx2.Client:
    return connect(url)


@st.cache_data(ttl=300, show_spinner=False)
def reports(_api: Api) -> list[DocumentOut]:
    return _api.documents()


def main() -> None:
    st.set_page_config("Censei", page_icon=":material/menu_book:", initial_sidebar_state="expanded")
    st.html(STYLE)
    login = account.current()
    account.keep(login)
    api = Api(connection(API_URL), login.token if login else None)
    try:
        if not st.session_state.get("was_ready"):
            if not setup_is_fine(api):
                return
            st.session_state.was_ready = True
        if login is None:
            account.welcome(api)
            return
        session = open_chat(api)
        sidebar(api, login, session)
        chat.show(api, session, reports(api))
    except LoggedOutError as error:
        account.forget(str(error))
        st.rerun()
    except ApiDownError:
        st.session_state.was_ready = False
        setup_is_fine(api)
    except ApiError as error:
        st.error(str(error), icon=":material/error:")


def open_chat(api: Api) -> SessionDetail | None:
    """The chat in the address bar, so that a reload or a bookmark opens the same one."""
    if chat_id := st.query_params.get("chat"):
        try:
            return api.session(chat_id)
        except LoggedOutError:
            raise
        except ApiError:
            st.query_params.clear()
            st.toast("That chat doesn't exist any more.")
    return None


def setup_is_fine(api: Api) -> bool:
    """If something isn't running, says what, and the command that fixes it."""
    try:
        found = api.readiness()
    except ApiDownError:
        problems = [("The API can't be reached", "docker compose up -d api")]
    else:
        if found.ready:
            return True
        problems = [(check.name, check.fix or "") for check in found.checks if not check.ok]
        fine = [check.name for check in found.checks if check.ok]
        if fine:
            st.caption(f"Working: {', '.join(fine)}")
    st.title("Almost ready", anchor=False)
    for name, fix in problems:
        with st.container(border=True):
            st.markdown(f":material/build: **{name}** needs attention")
            st.code(fix, language=None)
    st.button("Check again", type="primary", icon=":material/refresh:")
    return False


def sidebar(api: Api, login: Token, session: SessionDetail | None) -> None:
    with st.sidebar:
        st.markdown("### Censei")
        st.button("New chat", icon=":material/add:", on_click=_open, args=(None,), width="stretch")
        for past in api.sessions():
            is_open = session is not None and past.id == session.id
            title, delete = st.columns([5, 1], gap="small") if is_open else (st.container(), None)
            title.button(
                past.title,
                key=f"open-{past.id}",
                type="secondary" if is_open else "tertiary",
                on_click=_open,
                args=(past.id.hex,),
            )
            if delete:
                with delete.popover("", icon=":material/delete:", type="tertiary"):
                    st.markdown("Delete this chat for good?")
                    args = (api, past.id.hex)
                    st.button("Delete", type="primary", on_click=_delete, args=args)
        st.divider()
        st.text(login.email)
        st.button(
            "Log out", type="tertiary", icon=":material/logout:", on_click=_leave, args=(api,)
        )


def _open(chat_id: str | None) -> None:
    st.query_params.clear()
    if chat_id:
        st.query_params["chat"] = chat_id


def _delete(api: Api, chat_id: str) -> None:
    api.delete_session(chat_id)
    st.query_params.clear()


def _leave(api: Api) -> None:
    api.logout()
    account.forget()


main()
