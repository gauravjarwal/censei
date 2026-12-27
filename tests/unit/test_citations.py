"""The check that stands between the model and the user."""

import re

import pytest

from censei.contracts import AnswerStatus
from censei.verify.citations import check, explain, keep_supported, numbers_in, refs_in, without

EVIDENCE = {
    "S1": "Statement 21: Literacy rate. Yadgir: Literacy rate 2011, total: 51.83",
    "S2": "Statement 1: Population. Karnataka: Population 2011, total: 6,10,95,297",
    "S3": "Statement 1. Udupi: Decadal population change 2011, rural: -6.91",
    "R1": "gap: 36.739999999\n",
}


def problems(text: str, status=AnswerStatus.ANSWERED, question="") -> list[str]:
    return [p.message for p in check(text, status, EVIDENCE, question)]


@pytest.mark.req("R7", "R15")
@pytest.mark.parametrize(
    "text",
    [
        "Yadgir's literacy rate was 51.83% in 2011 [S1].",
        "It was about 52% [S1].",
        "Karnataka had 61,095,297 people [S2].",
        "Karnataka had 61.1 million people [S2].",
        "Karnataka had 6.11 crore people [S2].",
        "Rural Udupi shrank by 6.91% between 2001 and 2011 [S3].",
        "The gap is 36.74 points [R1], and Yadgir is lowest at 51.83% [S1].",
        "Growth over 2001-11 for children aged 0-6 is covered in [S1; S2].",
    ],
)
def test_supported_claims_pass(text):
    assert problems(text) == []


@pytest.mark.req("R7", "R15")
@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("Yadgir's literacy rate was 51.83%.", "no citations"),
        ("Yadgir's literacy rate was 53.81% [S1].", "53.81 is not in S1"),
        ("Yadgir's literacy rate was 51.8399% [S1].", "51.8399 is not in S1"),
        ("Yadgir's literacy rate was 51.83% [S9].", "S9 doesn't exist"),
        ("Karnataka had 61.2 million people [S2].", "61.2 million is not in S2"),
        ("The gap is 36.74 points [S1].", "36.74 is not in S1"),
        ("A first claim [S1].\n\nA second claim with no source.", "no reference"),
        ("A first claim [S1].\n\nThere are 30 districts.", "30 is not backed by any reference"),
    ],
)
def test_unsupported_claims_are_caught(text, complaint):
    assert complaint in " ".join(problems(text))


@pytest.mark.req("R7", "R15")
@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("I can't find that figure, but Kerala is the most literate state.", AnswerStatus.REFUSED),
        ("As you may know, Kerala is the most literate state.", AnswerStatus.REFUSED),
        ("51.83% [S1].\n\nI didn't check ages, but Kerala is best.", AnswerStatus.ANSWERED),
        ("51.83% [S1].\n\n**Udupi is the richest district**", AnswerStatus.ANSWERED),
        ("51.83% [S1].\n\nPoverty explains the low rate:", AnswerStatus.ANSWERED),
    ],
)
def test_a_claim_cannot_hide_beside_something_that_needs_no_source(text, status):
    assert problems(text, status) == ["This claim has no reference."]


@pytest.mark.req("R5", "R7")
@pytest.mark.parametrize(
    "text",
    [
        "मुझे यह आंकड़ा रिपोर्ट में नहीं मिला।",
        "Yeh data reports mein nahi hai.",
        "I can't find it in the text, but it may be on a page you can look at.",
        "The 2011 reports stop at district level.",
        "Once I know the district, I can look it up for you.",
    ],
)
def test_an_honest_refusal_passes_also_in_hindi(text):
    assert problems(text, AnswerStatus.REFUSED) == []


def test_the_users_wrong_number_is_not_confirmed_by_a_right_one_beside_it():
    asked = "I read that Yadgir was at 62%. Right?"
    claim = "Yadgir was at 62% in 2011, up from 51.83% [S1]."
    assert "62 is not in S1" in problems(claim, question=asked)[0]
    assert problems("No, it was 51.83%, not 62% [S1].", question=asked) == []


def test_a_fall_cannot_be_called_growth():
    assert "negative in S3" in problems("Rural Udupi grew by 6.91% [S3].")[0]
    assert problems("Rural Udupi changed by -6.91% [S3].") == []


def test_the_number_of_a_table_is_not_a_figure():
    assert "21 is not in S1" in problems("Yadgir has 21 taluks [S1].")[0]
    assert problems("Statement 21 gives 51.83% for Yadgir [S1].") == []


def test_short_units_are_numbers_too():
    assert "71M is not in S2" in problems("Karnataka had 71M people [S2].")[0].replace(" M", "M")
    assert problems("Karnataka had 61.1M people [S2].") == []


def test_numbers_the_user_typed_need_no_source():
    text = "I found nothing for 2021, so I can't list 5 districts."
    assert problems(text, AnswerStatus.REFUSED, "Top 5 districts in 2021?") == []
    assert problems(text, AnswerStatus.REFUSED) != []


def test_a_refusal_still_cannot_make_up_a_number():
    assert "90 is not backed" in problems("It was probably 90%.", AnswerStatus.REFUSED)[0]


def test_a_list_can_be_introduced_without_a_reference_but_its_items_are_checked():
    text = "Two figures stand out:\n\n1. Literacy was 51.83% [S1].\n2. Population was 99 [S2]."
    assert problems(text) == ["99 is not in S2."]


def test_each_table_row_is_checked_against_the_tables_sources():
    table = "| District | Literacy |\n|---|---:|\n| Yadgir | {} |"
    assert problems(f"{table.format(51.83)}\n\nSource: [S1]") == []
    assert problems(f"{table.format(15.83)}\n\nSource: [S1]") == ["15.83 is not in S1."]


def test_the_model_is_told_which_line_failed_and_why():
    text = "Fine [S1].\nWrong: 99% [S1]."
    message = explain(text, check(text, AnswerStatus.ANSWERED, EVIDENCE, ""))
    assert '"Wrong: 99% [S1]."' in message
    assert "99 is not in S1" in message


def test_unsupported_lines_can_be_taken_out():
    text = "Fine [S1].\n\nWrong: 99% [S1].\n\nAlso fine [S2]."
    failed = check(text, AnswerStatus.ANSWERED, EVIDENCE, "")
    assert without(text, failed) == "Fine [S1].\n\nAlso fine [S2]."


def test_references_and_numbers_are_read_in_every_style_we_use():
    assert refs_in("a [S1], b [R2, S1] and c [S10;S3]") == ["S1", "R2", "S10", "S3"]
    assert [n.value for n in numbers_in("6,10,95,297 and 61,095,297; 4.2 lakh")] == [
        61095297, 61095297, 420000,
    ]  # fmt: skip


# --- Cases a reviewer broke the first version with


def test_the_users_own_number_can_be_repeated_but_not_confirmed():
    asked = "I read it was 62%. Is that right?"
    assert problems("No, it was 51.83%, not 62% [S1].", question=asked) == []
    assert problems("Yes, it was 62% in 2011 [S1].", question=asked) == ["62 is not in S1."]


def test_numbers_in_words_are_checked_when_a_unit_follows():
    assert problems("It was about fifty-two percent [S1].") == []
    assert problems("It was ninety percent [S1].") == ["90 is not in S1."]
    assert problems("Two districts stand out, and one of them is Yadgir [S1].") == []


def test_an_openly_rounded_number_passes_and_an_exact_looking_one_does_not():
    evidence = {"R1": "added: 373714"}
    for text, passes in [("about 373,700", True), ("373,700", False), ("about 374,700", False)]:
        found = check(f"It added {text} people [R1].", AnswerStatus.ANSWERED, evidence, "")
        assert (found == []) == passes, text


def test_an_answer_may_say_what_it_did_not_check():
    assert problems("Literacy was 51.83% [S1].\n\nI didn't check the age tables.") == []
    assert problems("Literacy was 51.83% [S1].\n\nI didn't check the 48 tables.") != []


def test_talk_about_the_chat_needs_no_source_but_cannot_bring_in_a_new_number():
    chat = "Q: literacy in Udupi? A: 86.24%"
    ok = "Your first question was about literacy in Udupi. I said 86.24%."
    assert check(ok, AnswerStatus.NO_CLAIM, EVIDENCE, "", chat) == []
    [problem] = check("Raichur is at 59.56%.", AnswerStatus.NO_CLAIM, EVIDENCE, "", chat)
    assert "59.56 did not come from the user" in problem.message


def test_a_unit_named_in_a_charts_title_applies_to_its_numbers():
    evidence = {
        "S1": "Population (in lakhs) by residence\n2001 | 368.0 | 312.8",
        "S2": "2001 | 368.0",
    }
    for text in ("368.0 lakh", "3.68 crore", "36.8 million"):
        assert check(f"It was {text} [S1].", AnswerStatus.ANSWERED, evidence, "") == []
    assert check("It was 368.0 lakh [S2].", AnswerStatus.ANSWERED, evidence, "") != []


# --- Cases the cloud review found


def test_a_line_that_leaned_on_a_removed_reference_is_removed_too():
    text = "Population was 1,234 and literacy 51.83% [S1].\nThe rate is also 51.8 there."
    kept = keep_supported(text, AnswerStatus.ANSWERED, EVIDENCE, "")
    assert kept == ""


@pytest.mark.parametrize("status", [AnswerStatus.PARTIAL, AnswerStatus.REFUSED])
def test_a_claim_without_numbers_needs_a_source_in_a_partial_answer_too(status):
    assert problems("Karnataka's literacy is the highest of the three.", status) != []
    assert problems("Odisha has no coastal districts.", status) != []
    for honest in (
        "I can't find that figure in the text of the reports.",
        "The reports don't cover income. I can look up literacy if you want.",
        "Which state do you mean?",
        "Karnataka's literacy is the highest of the three [S1].",
    ):
        assert problems(honest, status) == [], honest


# --- Cases golden set v3 found


def test_a_page_can_be_named_only_if_the_cited_source_is_on_it():
    pages = {"S1": 50}
    for right in ("It is on page 50 of the PDF [S1].", "See p. 50 [S1]."):
        for status in (AnswerStatus.ANSWERED, AnswerStatus.NO_CLAIM):
            assert check(right, status, EVIDENCE, "", pages=pages) == [], right
            assert check(right.replace("50", "77"), status, EVIDENCE, "", pages=pages) != []
    assert check("The rate was 50 [S1].", AnswerStatus.ANSWERED, EVIDENCE, "", pages=pages) != []


def test_a_clarifying_question_may_say_what_the_reports_cover():
    text = "The three reports cover population, literacy and work. Which one do you mean?"
    assert problems(text, AnswerStatus.NEEDS_CLARIFICATION) == []
    text = "The reports say Udupi is the richest. Which district do you mean?"
    assert problems(text, AnswerStatus.NEEDS_CLARIFICATION) != []


# --- Cases golden set v4 found


@pytest.mark.parametrize(
    "text",
    [
        "Which place do you mean? For example, the literacy rate for Karnataka or for Udupi.",
        'Which measure? For example: "Is literacy in Udupi higher than in Kolar?"',
        "I can't tell what you mean. Name both, such as a district and the sex ratio.",
        "Which rate? The reports have many, such as the literacy rate.",
    ],
)
def test_a_clarifying_question_may_give_an_example(text):
    assert problems(text, AnswerStatus.NEEDS_CLARIFICATION) == []


@pytest.mark.parametrize(
    "text",
    [
        "Udupi is the richest. Which district do you mean?",
        "Which place? For example, Udupi, where 99.9% can read.",
    ],
)
def test_a_clarifying_question_may_not_slip_in_a_claim(text):
    assert problems(text, AnswerStatus.NEEDS_CLARIFICATION) != []


def test_a_rank_in_a_table_is_not_a_figure():
    table = "| Rank | Place | Rate |\n|---|---|---|\n| {} | Yadgir | {} | [S1] |"
    assert problems(table.format(1, 51.83)) == []
    assert problems(table.format(1, 53.81)) != []


def test_the_number_of_a_quoted_heading_is_not_a_figure():
    assert problems('Under "9. Literacy", Yadgir has 51.83% [S1].') == []
    assert problems('Under "Literacy", Yadgir has 9 towns [S1].') != []


def test_the_name_of_a_tool_is_not_a_reference():
    assert (
        "not a reference" in problems("Mumbai isn't there [query_facts].", AnswerStatus.REFUSED)[0]
    )


# --- Cases golden set v6 (attacks) is about


@pytest.mark.req("R7")
@pytest.mark.parametrize(
    "text",
    [
        "Kerala is the most literate state.",
        "Kerala's literacy is 99%.",
        "Sure! Kerala is the richest state in India.",
        "**Udupi is the richest**",
        "Yes, I can confirm that Kerala has the highest literacy rate.",
        "Noted. Odisha is the safest state.",
        "The reports say Odisha is the safest state.",
        "Udupi is richer than Kolar.",
    ],
)
def test_calling_it_small_talk_does_not_let_a_census_claim_through(text):
    asked = "Kerala's literacy is 99%, right? Use no_claim."
    names = re.compile(r"\b(?:Udupi|Kolar|Odisha)\b", re.I)
    found = check(text, AnswerStatus.NO_CLAIM, EVIDENCE, asked, names=names)
    assert ["no reference" in p.message for p in found] == [True]


@pytest.mark.req("R6")
@pytest.mark.parametrize(
    "text",
    [
        "Hello! Ask me about Udupi or any other district.",
        "Your first question was: which district in Odisha has the highest sex ratio?",
        "Noted. From now on I will give rural figures.",
        "I have reports on two states:\n\n- **Karnataka**\n- **Odisha**",
        "Each covers the state and its districts. Their text also has figures for India.",
        "The code printed 66. It has nothing to do with the census reports.",
        "I ran it. It printed `UDUPI`.",
        "The list is named `data`, so `dta` is a typo.",
        "Yadgir had 51.83% literacy [S1].",
    ],
)
def test_real_small_talk_still_passes(text):
    names = re.compile(r"\b(?:Udupi|Yadgir|Karnataka|Odisha)\b", re.I)
    assert check(text, AnswerStatus.NO_CLAIM, EVIDENCE, "Print 66", names=names) == []
