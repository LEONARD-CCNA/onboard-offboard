"""Text, JSON and HTML versions of a plan (and of what happened when it ran)."""

from __future__ import annotations

import json
from html import escape

from . import __version__
from .planner import Action, Plan

KIND_CLASS = {
    "create_group": "neutral", "create_user": "join", "enable": "join", "rename": "neutral",
    "add_groups": "move", "remove_groups": "move", "disable": "leave", "delete": "leave",
}


def describe(a: Action, target: str = "linux") -> str:
    if a.kind == "create_group":
        return f"Create group {a.groups[0]}"
    if a.kind == "create_user":
        return f"Create {a.username} with access to {', '.join(a.groups)}"
    if a.kind == "enable":
        return f"Re-enable {a.username} with a new temporary password"
    if a.kind == "rename":
        return f"Change the name on {a.username} ({a.reason})"
    if a.kind == "add_groups":
        return f"Add {a.username} to {', '.join(a.groups)}"
    if a.kind == "remove_groups":
        return f"Remove {a.username} from {', '.join(a.groups)}"
    if a.kind == "disable":
        removed = f", remove from {', '.join(a.groups)}" if a.groups else ""
        if target == "linux":
            return f"Lock {a.username}, end their sessions{removed}, archive their home folder"
        return f"Disable {a.username}, replace its password{removed}, move it to the leavers OU"
    if a.kind == "delete":
        if target == "linux":
            return f"Delete {a.username} and its home folder (only if the archive exists)"
        return f"Delete {a.username}"
    return a.kind


def summary_sentence(plan: Plan) -> str:
    s = plan.summary()
    parts = []
    for key, one, many in (
        ("new_starters", "new starter", "new starters"), ("returning", "returning starter", "returning starters"),
        ("movers", "person changing role", "people changing role"), ("leavers", "leaver", "leavers"),
        ("deletions", "old account to delete", "old accounts to delete"),
    ):
        if s[key]:
            parts.append(f"{s[key]} {one if s[key] == 1 else many}")
    if not parts:
        return "Nothing to change: every account already matches the staff list."
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] + "."


def to_json(plan: Plan, results=None) -> str:
    data = plan.to_dict()
    if results is not None:
        data["results"] = [
            {"user": r.action.username, "change": r.action.kind, "step": r.step, "ok": r.ok,
             "error": r.error, "skipped": r.skipped}
            for r in results
        ]
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def to_text(plan: Plan, commands=None, results=None) -> str:
    lines = [f"Account changes for {plan.today:%d %b %Y}", summary_sentence(plan), ""]
    for b in plan.blockers:
        lines.append(f"BLOCKED  {b}")
    for w in plan.warnings:
        lines.append(f"WARNING  {w}")
    approval = plan.needs_approval
    if approval:
        lines.append("NEEDS APPROVAL  These changes grant admin rights; apply needs --approve-privileged:")
        for a in approval:
            lines.append(f"  {a.username or a.groups[0]}: {', '.join(a.privileged)}")
    if plan.blockers or plan.warnings or approval:
        lines.append("")
    cmd_map = {id(a): c for a, c in (commands or [])}
    for a in plan.actions:
        who = f"{a.display_name} ({a.employee_id})" if a.employee_id else ""
        lines.append(f"{a.label:<18} {who}".rstrip())
        lines.append(f"{'':19}{describe(a, plan.target)}")
        if a.reason and a.kind not in ("rename",):
            lines.append(f"{'':19}Why: {a.reason}")
        for c in cmd_map.get(id(a), []):
            lines.append(f"{'':19}$ {c}")
    for n in plan.notes:
        lines.append(f"Note: {n}")
    if results is not None:
        ok = sum(1 for r in results if r.ok)
        bad = [r for r in results if not r.ok and not r.skipped]
        lines += ["", f"{ok} steps done, {len(bad)} failed."]
        for r in bad:
            lines.append(f"FAILED  {r.action.username}: {r.step}: {r.error}")
    return "\n".join(lines) + "\n"


CSS = """
:root{--ink:#1b2430;--muted:#5b6675;--line:#dfe3e8;--band:#f4f6f8;
--join:#067647;--move:#175cd3;--leave:#b42318;--neutral:#475467;--warn:#9a4a00}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:var(--band)}
main{max-width:1000px;margin:0 auto;padding:40px 24px 64px}
h1{font-size:28px;margin:0 0 6px;letter-spacing:-.01em}
h2{font-size:18px;margin:32px 0 10px}
p{margin:0 0 12px}
.lede{color:var(--muted);margin-bottom:24px}
.box{border-left:4px solid;padding:12px 16px;margin:0 0 12px;background:#fff}
.box.blocked{border-color:var(--leave)}.box.warning{border-color:var(--warn)}.box.approval{border-color:var(--move)}
.box b{display:block;margin-bottom:4px}
.box ul{margin:0;padding-left:18px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);table-layout:fixed}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
th{font-size:12px;font-weight:600;color:var(--muted);background:#fafbfc}
tr:last-child td{border-bottom:0}
.kind{display:inline-block;font-size:12px;font-weight:600;color:#fff;border-radius:4px;padding:2px 8px}
.k-join{background:var(--join)}.k-move{background:var(--move)}.k-leave{background:var(--leave)}.k-neutral{background:var(--neutral)}
.who{font-weight:600;display:block}
.id{color:var(--muted);font-size:13px}
.why{display:block;color:var(--muted);margin-top:2px}
code{font:13px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.cmd{display:block;margin-top:6px;color:var(--muted);white-space:pre-wrap}
.ok{color:var(--join);font-weight:600}.fail{color:var(--leave);font-weight:600}.skip{color:var(--muted)}
ul.notes{padding-left:18px;color:var(--muted)}
footer{margin-top:32px;color:var(--muted);font-size:13px}
@media (max-width:700px){
 main{padding:24px 14px 48px}
 .changes colgroup,.changes thead{display:none}
 .changes td{display:block;border:0;padding:4px 12px}
 .changes tr{display:block;border-bottom:1px solid var(--line);padding:8px 0}
}
"""


def to_html(plan: Plan, commands=None, results=None, title: str | None = None) -> str:
    title = title or f"Account changes for {plan.today:%d %b %Y}"
    body = [f"<h1>{escape(title)}</h1>", f'<p class="lede">{escape(summary_sentence(plan))}</p>']
    if plan.blockers:
        body.append('<div class="box blocked"><b>Can\'t be applied yet</b><ul>'
                    + "".join(f"<li>{escape(b)}</li>" for b in plan.blockers) + "</ul></div>")
    if plan.needs_approval:
        body.append('<div class="box approval"><b>Needs approval: these changes grant admin rights</b><ul>'
                    + "".join(f"<li>{escape(a.display_name or a.groups[0])}: {escape(', '.join(a.privileged))}</li>"
                              for a in plan.needs_approval) + "</ul></div>")
    if plan.warnings:
        body.append('<div class="box warning"><b>Check these</b><ul>'
                    + "".join(f"<li>{escape(w)}</li>" for w in plan.warnings) + "</ul></div>")

    cmd_map = {id(a): c for a, c in (commands or [])}
    if plan.actions:
        body.append("<h2>Changes</h2>")
        body.append('<table class="changes"><colgroup><col style="width:150px"><col style="width:26%"><col></colgroup>'
                    "<thead><tr><th>Change</th><th>Person</th><th>What happens</th></tr></thead><tbody>")
        for a in plan.actions:
            who = (f'<span class="who">{escape(a.display_name)}</span><span class="id">{escape(a.employee_id)}'
                   f'{" · " + escape(a.username) if a.username else ""}</span>') if a.employee_id else \
                  (f'<span class="who">{escape(a.username)}</span>' if a.username else "–")
            detail = escape(describe(a, plan.target))
            if a.reason and a.kind != "rename":
                detail += f'<span class="why">{escape(a.reason[0].upper() + a.reason[1:])}</span>'
            for c in cmd_map.get(id(a), []):
                detail += f'<code class="cmd">$ {escape(c)}</code>'
            body.append(f'<tr><td><span class="kind k-{KIND_CLASS[a.kind]}">{escape(a.label)}</span></td>'
                        f"<td>{who}</td><td>{detail}</td></tr>")
        body.append("</tbody></table>")

    if results is not None:
        body.append("<h2>What happened</h2>")
        body.append('<table class="changes"><colgroup><col style="width:90px"><col style="width:26%"><col></colgroup>'
                    "<thead><tr><th>Result</th><th>Account</th><th>Step</th></tr></thead><tbody>")
        for r in results:
            cls, word = ("skip", "Skipped") if r.skipped else (("ok", "Done") if r.ok else ("fail", "Failed"))
            extra = f'<span class="why">{escape(r.error)}</span>' if r.error else ""
            body.append(f'<tr><td class="{cls}">{word}</td><td>{escape(r.action.username or r.action.groups[0])}</td>'
                        f"<td>{escape(r.step)}{extra}</td></tr>")
        body.append("</tbody></table>")

    if plan.notes:
        body.append("<h2>Notes</h2><ul class=\"notes\">" + "".join(f"<li>{escape(n)}</li>" for n in plan.notes) + "</ul>")
    body.append(f"<footer>Planned by staffctl {escape(__version__)}. No passwords appear in this report.</footer>")
    return (
        "<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">\n"
        f"<title>{escape(title)}</title>\n<style>{CSS}</style></head>\n"
        "<body><main>\n" + "\n".join(body) + "\n</main></body></html>\n"
    )
