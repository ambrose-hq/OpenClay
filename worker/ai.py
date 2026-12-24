"""Fill one cell of an AI column."""

from shared.ai_column import Refused, accept, question
from worker.research import Unsupported, chat, chat_ceiling, typed


def write(spec, values, meter):
    """Ask once, and once more if the answer broke a rule. Never keep a broken one."""
    refused = None
    for step in ("chat", "chat.again"):
        prompt = question(spec, values, refused)
        if prompt is None:  # Nothing to pay for.
            break
        ceiling = chat_ceiling(spec["provider"], spec["model"], prompt, meter)
        if refused and not meter.affords(step, ceiling):
            break
        reply = chat(spec, prompt, meter, step=step)
        try:
            return typed(spec["value_type"], accept(spec, values, reply))
        except Refused as error:
            refused = str(error)
    raise Unsupported


def ai_cell(spec, fields, parents, meter):
    """The value, with the sources of every fact it was written from."""
    values = {**fields, **{name: p.value for name, p in parents.items()}}
    sources = {i for p in parents.values() for i in p.evidence_ids}
    return write(spec, values, meter), sorted(sources)
