"""Label the claims that have no label yet: `make label`. Each answer is saved at once."""

import json
from pathlib import Path

import streamlit as st

from evals.judge.claims import CLAIMS, Claim

LABELS = Path(__file__).with_name("labels.json")
PAGES = Path("data/pages")
# The judge has the same rules in its instructions.
RULES = """Judge only by the text on the right, not by what you know. Rounding is fine. If the claim
says "highest" or "third" and the text shows only one place, not all is shown. Skip over sentences
like "I can't find ...": they aren't about what a source says."""


def load() -> dict[str, str]:
    labels: dict[str, str] = json.loads(LABELS.read_text()) if LABELS.exists() else {}
    return labels


def save(claim_id: str, label: str | None) -> None:
    labels = load()
    if label:
        labels[claim_id] = label
    else:
        labels.popitem()
    LABELS.write_text(json.dumps(labels, indent=1) + "\n")


def main() -> None:
    st.set_page_config("Label claims", layout="wide")
    claims = [Claim.model_validate(c) for c in json.loads(CLAIMS.read_text())]
    labels = load()
    left = [c for c in claims if c.id not in labels]
    st.progress(1 - len(left) / len(claims), f"{len(labels)} of {len(claims)} done")
    if not left:
        st.success("All done. Thank you. Now run: make judge-check")
        return
    claim = left[0]
    said, source = st.columns(2, gap="large")
    with said:
        st.caption(f"Someone asked: {claim.question}")
        st.markdown("#### Does the source say this?")
        with st.container(border=True):
            st.markdown(claim.text)
        yes, no, partly, unsure = st.columns(4)
        yes.button("Yes, all of it", shortcut="Y", on_click=save, args=(claim.id, "supported"))
        no.button("It says otherwise", shortcut="N", on_click=save, args=(claim.id, "contradicted"))
        partly.button("Not all shown", shortcut="P", on_click=save, args=(claim.id, "not_shown"))
        unsure.button("Can't tell", shortcut="U", on_click=save, args=(claim.id, "unsure"))
        if labels:
            st.button("Undo", shortcut="Z", type="tertiary", on_click=save, args=("", None))
        st.caption(RULES)
    with source:
        for s in claim.sources:
            st.markdown(f"**[{s.ref}]** {s.where}")
            st.text(s.text)
            picture = PAGES / str(s.document) / f"{s.page or 0:03}.webp"
            if picture.exists():
                with st.expander("Show the page"):
                    st.image(str(picture))


main()
