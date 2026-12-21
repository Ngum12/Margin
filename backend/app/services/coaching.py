"""Explain a recorded deduction without inventing mistakes or disclosing a hidden key."""

from app.db.models import ErrorCategory, Question


def advice(
    q: Question,
    score: int | None,
    missed: list[tuple[ErrorCategory | None, str]],
    language: str,
    reveal: bool = False,
) -> str:
    if score is None or score >= q.max_half_marks:
        return ""
    fr = language == "fr"
    loss = (q.max_half_marks - score) / 2
    reason = f"{loss:g} pt manquant" if fr else f"{loss:g} mark lost"
    if loss > 1:
        reason = f"{loss:g} pts manquants" if fr else f"{loss:g} marks lost"
    categories = {cat for cat, _ in missed}
    if ErrorCategory.TRANSCRIPTION_UNCERTAIN in categories:
        hint = (
            "Vérifiez la lecture de votre copie avec le professeur."
            if fr
            else "Check the reading against your original with your teacher."
        )
    elif not missed or q.groups or any((p.rules or {}).get("depends_on") for p in q.points):
        hint = (
            "Vérifiez les étapes requises et les critères liés."
            if fr
            else "Check the required steps and which marks depend on earlier work."
        )
    elif ErrorCategory.OMITTED in categories:
        hint = (
            "Soulignez chaque consigne et répondez à chaque partie."
            if fr
            else "A part was marked missing. Underline each instruction and answer it in turn."
        )
    elif ErrorCategory.LANGUAGE_EXPRESSION in categories:
        hint = (
            "Précisez votre idée et reliez-la à un exemple."
            if fr
            else "Make your meaning clearer. State the idea and support it with an example."
        )
    elif any(
        term in (q.prompt_text or "").casefold()
        for term in ("graph", "axes", "plot ", "courbe", "histogram")
    ):
        hint = (
            "Vérifiez les axes, leurs unités et les intervalles. Replacez deux points."
            if fr
            else "Check the axes, units and scale intervals. Replot two points to verify."
        )
    elif any(
        term in (q.prompt_text or "").casefold() for term in ("map ", " map", "carte ", " carte")
    ):
        hint = (
            "Reliez vos symboles à la légende. Vérifiez la direction et la position."
            if fr
            else "Match symbols to the key. Check direction and location against the map."
        )
    elif any(
        term in (q.prompt_text or "").casefold()
        for term in ("compare", "contrast", "comparer", "différence")
    ):
        hint = (
            "Appliquez le même critère aux deux cas puis précisez la différence."
            if fr
            else "Apply the same criterion to both examples and state the difference."
        )
    elif any(
        term in (q.prompt_text or "").casefold()
        for term in ("justify", "explain", "explique", "justifie", "discuss", "discute")
    ):
        hint = (
            "Justifiez votre idée avec un fait et expliquez le lien avec la question."
            if fr
            else "Support your claim with a fact and explain how it answers the question."
        )
    elif q.answer_space == "drawing":
        hint = (
            "Comparez les positions, les légendes et les liens avec la consigne."
            if fr
            else "Compare each label, position and connection with the task."
        )
    elif q.answer_space == "working":
        hint = (
            "Reprenez chaque étape et vérifiez les signes et les unités."
            if fr
            else "Show each step. Check signs and units against the original values."
        )
    else:
        hint = (
            "Reprenez la notion demandée et justifiez-la avec un exemple précis."
            if fr
            else "Revisit the key idea. Explain it using one specific detail from the question."
        )
    if (
        reveal
        and missed
        and not q.groups
        and ErrorCategory.TRANSCRIPTION_UNCERTAIN not in categories
    ):
        target = " ".join(missed[0][1].split())
        if target:
            hint += (" À vérifier — " if fr else " Check against — ") + target[:150]
    return reason + ". " + hint
