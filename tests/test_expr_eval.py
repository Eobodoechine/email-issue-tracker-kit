"""Tests for expr_eval.py. Run: python3 -m pytest -q tests/test_expr_eval.py  or  python3 tests/test_expr_eval.py"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from expr_eval import ExprError, evaluate, render, to_string  # noqa: E402
import due_date_rules  # noqa: E402

CTX = {"now": "2026-12-09T06:53:00Z"}


def ev(e, ctx=None):
    return evaluate(e, ctx if ctx is not None else CTX)


def load_flow(name):
    with open(os.path.join(ROOT, "out", name), encoding="utf-8") as f:
        return json.load(f)["properties"]["definition"]


def find_action(node, name):
    """Recursively find an action by name inside a definition (actions / else / nested)."""
    if isinstance(node, dict):
        acts = node.get("actions")
        if isinstance(acts, dict) and name in acts:
            return acts[name]
        for v in node.values():
            r = find_action(v, name)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = find_action(v, name)
            if r is not None:
                return r
    return None


PROC = load_flow("process_email.v1.clientdata.json")
DAILY = load_flow("daily_check.v1.clientdata.json")


def inputs_of(flow, name):
    a = find_action(flow, name)
    assert a is not None, name
    return a["inputs"]


class Literals(unittest.TestCase):
    def test_literals(self):
        self.assertEqual(ev("'it''s'"), "it's")
        self.assertEqual(ev("5"), 5)
        self.assertEqual(ev("-1"), -1)
        self.assertEqual(ev("2.5"), 2.5)
        self.assertIs(ev("true"), True)
        self.assertIs(ev("false"), False)
        self.assertIsNone(ev("null"))

    def test_whitespace_and_case_insensitive_function_names(self):
        self.assertEqual(ev(" CONCAT( 'a' , 'b' ) "), "ab")


class Logic(unittest.TestCase):
    def test_if(self):
        self.assertEqual(ev("if(true,'a','b')"), "a")
        self.assertEqual(ev("if(false,'a','b')"), "b")

    def test_if_lazy_and_eager(self):
        self.assertEqual(ev("if(true,'ok',substring('a',5,1))"), "ok")  # untaken branch not evaluated
        with self.assertRaises(ExprError):
            evaluate("if(true,'ok',substring('a',5,1))", {"eager": True})

    def test_if_requires_bool(self):
        with self.assertRaises(ExprError):
            ev("if('true','a','b')")

    def test_and_or_not(self):
        self.assertIs(ev("and(true,true)"), True)
        self.assertIs(ev("and(true,false)"), False)
        self.assertIs(ev("or(false,true)"), True)
        self.assertIs(ev("or(false,false)"), False)
        self.assertIs(ev("not(false)"), True)
        with self.assertRaises(ExprError):
            ev("and(true,1)")

    def test_equals(self):
        self.assertIs(ev("equals(1,1)"), True)
        self.assertIs(ev("equals(1,1.0)"), True)
        self.assertIs(ev("equals(1,'1')"), False)
        self.assertIs(ev("equals(true,1)"), False)
        self.assertIs(ev("equals(null,null)"), True)
        self.assertIs(ev("equals(createArray(1,2),createArray(1,2))"), True)
        # PLATFORM-UNVERIFIED: string equality implemented case-sensitive
        self.assertIs(ev("equals('a','A')"), False)

    def test_comparisons(self):
        self.assertIs(ev("greater(2,1)"), True)
        self.assertIs(ev("greater(1,1)"), False)
        self.assertIs(ev("greaterOrEquals(1,1)"), True)
        self.assertIs(ev("less(1,2)"), True)
        self.assertIs(ev("lessOrEquals(2,2)"), True)
        self.assertIs(ev("less('2026-01-01','2026-02-01')"), True)
        with self.assertRaises(ExprError):
            ev("greater(1,'1')")

    def test_contains(self):
        self.assertIs(ev("contains('abc','b')"), True)
        self.assertIs(ev("contains('abc','B')"), False)  # case-sensitive per docs
        self.assertIs(ev("contains(createArray('a','b'),'b')"), True)
        self.assertIs(ev("contains(createArray('a','b'),'c')"), False)
        self.assertIs(ev("contains(json('{\"k\":1}'),'k')"), True)
        self.assertIs(ev("contains(json('{\"k\":1}'),'z')"), False)

    def test_startswith_endswith_case_insensitive(self):
        self.assertIs(ev("startsWith('[Tracker Check] x','[tracker check]')"), True)
        self.assertIs(ev("startsWith('x','y')"), False)
        self.assertIs(ev("endsWith('hello.PDF','.pdf')"), True)

    def test_empty(self):
        for e in ("''", "null", "createArray()" if False else "json('[]')", "json('{}')"):
            self.assertIs(ev(f"empty({e})"), True, e)
        self.assertIs(ev("empty('x')"), False)
        self.assertIs(ev("empty(createArray(1))"), False)
        with self.assertRaises(ExprError):
            ev("empty(5)")

    def test_coalesce(self):
        self.assertEqual(ev("coalesce(null,null,'x','y')"), "x")
        self.assertEqual(ev("coalesce('','x')"), "")  # empty string is not null
        self.assertIsNone(ev("coalesce(null,null)"))


class Strings(unittest.TestCase):
    def test_concat(self):
        self.assertEqual(ev("concat('a','b','c')"), "abc")
        self.assertEqual(ev("concat('n',1,true,null)"), "n1True")
        self.assertEqual(ev("concat(createArray(1),createArray(2))"), [1, 2])

    def test_substring(self):
        self.assertEqual(ev("substring('abcdef',1,3)"), "bcd")
        self.assertEqual(ev("substring('abcdef',2)"), "cdef")
        self.assertEqual(ev("substring('abc',0,3)"), "abc")

    def test_take_on_text(self):
        # Observed live: take('',5) -> '' (S3), take('abcdef',2) -> 'ab' (S4), substring('abc',2,1) -> 'c' (S6)
        self.assertEqual(ev("take('',5)"), "")
        self.assertEqual(ev("take('abcdef',2)"), "ab")
        self.assertEqual(ev("take('ab',5)"), "ab")
        self.assertEqual(ev("substring('abc',2,1)"), "c")

    def test_substring_errors(self):
        # Observed live (probe 2026-12-09): S1 substring('abc',3,0), S2 substring('',0,0), S5 substring('abc',3) all failed.
        for e in ("substring('abc',3,0)", "substring('',0,0)", "substring('abc',3)",
                  "substring('abc',4,0)", "substring('abc',0,4)", "substring('abc',-1,1)",
                  "substring('abc',1,-1)", "substring(null,0,1)", "substring('abc','a',1)"):
            with self.assertRaises(ExprError, msg=e):
                ev(e)

    def test_case_trim(self):
        self.assertEqual(ev("toLower('AbC')"), "abc")
        self.assertEqual(ev("toUpper('AbC')"), "ABC")
        self.assertEqual(ev("trim('  a b \t\n')"), "a b")
        with self.assertRaises(ExprError):
            ev("toLower(null)")
        with self.assertRaises(ExprError):
            ev("trim(null)")

    def test_replace(self):
        self.assertEqual(ev("replace('a-b-c','-','')"), "abc")
        self.assertEqual(ev("replace('it''s','''','')"), "its")
        self.assertEqual(ev("replace('Aa','a','x')"), "Ax")  # case-sensitive
        with self.assertRaises(ExprError):
            ev("replace('a','','x')")

    def test_split_first_last(self):
        self.assertEqual(ev("split('a,b,c',',')"), ["a", "b", "c"])
        self.assertEqual(ev("split('',']')"), [""])
        self.assertEqual(ev("first(split('x]y',']'))"), "x")
        self.assertEqual(ev("last(split('a[ISS-1] b[ISS-22]','[ISS-'))"), "22]")
        self.assertEqual(ev("first('abc')"), "a")
        self.assertEqual(ev("last('abc')"), "c")
        self.assertIsNone(ev("first(json('[]'))"))
        self.assertIsNone(ev("last(json('[]'))"))
        with self.assertRaises(ExprError):
            ev("first(null)")

    def test_join(self):
        self.assertEqual(ev("join(createArray('a','b'),', ')"), "a, b")
        self.assertEqual(ev("join(json('[]'),',')"), "")

    def test_length(self):
        self.assertEqual(ev("length('abc')"), 3)
        self.assertEqual(ev("length(json('[1,2]'))"), 2)
        self.assertEqual(ev("length('a\U0001F600')"), 3)  # UTF-16 units, as the cloud counts (register L3)
        for e in ("length(null)", "length(json('{\"a\":1}'))"):  # an object fails in the cloud (register L5)
            with self.assertRaises(ExprError, msg=e):
                ev(e)

    def test_decode_uri(self):
        self.assertEqual(ev("decodeUriComponent('%0A')"), "\n")
        self.assertEqual(ev("decodeUriComponent('a%20b')"), "a b")

    def test_string(self):
        self.assertEqual(ev("string(5)"), "5")
        self.assertEqual(ev("string(1.5)"), "1.5")
        self.assertEqual(ev("string(null)"), "")
        self.assertEqual(ev("string(true)"), "True")
        self.assertEqual(ev("string(false)"), "False")
        self.assertEqual(ev("string(json('{\"a\":[1,2]}'))"), '{"a":[1,2]}')
        self.assertEqual(to_string([1, "x"]), '[1,"x"]')


class Numbers(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(ev("add(1,2)"), 3)
        self.assertEqual(ev("sub(1,2)"), -1)
        self.assertEqual(ev("mul(3,4)"), 12)
        self.assertEqual(ev("add(1.5,1)"), 2.5)

    def test_div_mod(self):
        self.assertEqual(ev("div(11,5)"), 2)
        self.assertEqual(ev("div(-11,5)"), -2)
        self.assertEqual(ev("div(1.0,4)"), 0.25)
        self.assertEqual(ev("mod(7,4)"), 3)
        self.assertEqual(ev("mod(-7,4)"), -3)
        with self.assertRaises(ExprError):
            ev("div(1,0)")
        with self.assertRaises(ExprError):
            ev("mod(1,0)")

    def test_min_max(self):
        self.assertEqual(ev("min(3,1,2)"), 1)
        self.assertEqual(ev("max(3,1,2)"), 3)
        self.assertEqual(ev("max(createArray(1,9,4))"), 9)
        with self.assertRaises(ExprError):
            ev("min('a',1)")

    def test_int(self):
        self.assertEqual(ev("int('08')"), 8)
        self.assertEqual(ev("int('-3')"), -3)
        self.assertEqual(ev("int(2.9)"), 2)
        self.assertEqual(ev("int(' 5')"), 5)  # surrounding spaces are allowed (register IN3)
        for e in ("int('x1')", "int('')", "int('1.5')", "int(null)"):
            with self.assertRaises(ExprError, msg=e):
                ev(e)

    def test_format_number(self):
        self.assertEqual(ev("formatNumber(3,'0000')"), "0003")
        self.assertEqual(ev("formatNumber(12345,'0000')"), "12345")
        self.assertEqual(ev("formatNumber(7,'000')"), "007")
        self.assertEqual(ev("formatNumber(1234.5,'#,##0.00')"), "1,234.50")
        self.assertEqual(ev("formatNumber(0.5,'0')"), "1")  # PLATFORM-UNVERIFIED rounding (half away from zero)
        self.assertEqual(ev("formatNumber(1234.567,'N2')"), "1,234.57")
        with self.assertRaises(ExprError):
            ev("formatNumber(null,'0000')")


class Collections(unittest.TestCase):
    def test_union(self):
        self.assertEqual(ev("union(createArray('a','b'),createArray('b','c'))"), ["a", "b", "c"])
        self.assertEqual(ev("union(json('{\"a\":1,\"b\":1}'),json('{\"b\":2}'))"), {"a": 1, "b": 2})
        self.assertEqual(ev("union(json('[]'),json('[]'))"), [])
        with self.assertRaises(ExprError):
            ev("union(json('[]'),json('{}'))")

    def test_take_create_array(self):
        self.assertEqual(ev("take(createArray(1,2,3),2)"), [1, 2])
        self.assertEqual(ev("take(createArray(1),5)"), [1])
        self.assertEqual(ev("take('abcdef',3)"), "abc")
        self.assertEqual(ev("createArray('x')"), ["x"])
        with self.assertRaises(ExprError):
            ev("take(createArray(1),-1)")

    def test_json(self):
        self.assertEqual(ev("json('{}')"), {})
        self.assertEqual(ev("json('{\"a\":[1,2]}')"), {"a": [1, 2]})
        with self.assertRaises(ExprError):
            ev("json('not json')")

    def test_sort(self):
        rows = [{"EventAt": "2026-03-01", "n": 1}, {"EventAt": "2026-01-01", "n": 2}, {"EventAt": "2026-02-01", "n": 3}]
        ctx = {"body": {"E": rows}}
        self.assertEqual(evaluate("last(sort(body('E'),'EventAt'))?['n']", ctx), 1)
        self.assertEqual(evaluate("first(sort(body('E'),'EventAt'))?['n']", ctx), 2)
        self.assertEqual(ev("sort(createArray(3,1,2))"), [1, 2, 3])
        with self.assertRaises(ExprError):
            ev("sort(createArray(1,'a'))")


class DateTime(unittest.TestCase):
    def test_format_date_time(self):
        self.assertEqual(ev("formatDateTime('2026-12-09T06:53:00Z','yyyy-MM-dd')"), "2026-12-09")
        self.assertEqual(ev("formatDateTime('2026-12-09T06:53:00Z','dddd')"), "Wednesday")
        self.assertEqual(ev("formatDateTime('2026-12-09T06:53:07Z','HH:mm:ss')"), "06:53:07")
        self.assertEqual(ev("formatDateTime('2026-12-09T16:53:00Z','hh:mm tt')"), "04:53 PM")
        self.assertEqual(ev("formatDateTime('2026-12-09','MMM d, yy')"), "Dec 9, 26")
        self.assertEqual(ev("formatDateTime('2026-12-09T06:53:00Z')"), "2026-12-09T06:53:00.0000000Z")
        with self.assertRaises(ExprError):
            ev("formatDateTime('nonsense','yyyy')")

    def test_ticks(self):
        self.assertEqual(ev("ticks('0001-01-01T00:00:00Z')"), 0)
        self.assertEqual(ev("ticks('1970-01-01T00:00:00Z')"), 621355968000000000)
        self.assertEqual(ev("ticks('2026-12-10')"), ev("ticks('2026-12-10T00:00:00Z')"))
        self.assertEqual(ev("sub(ticks('2026-12-10'),ticks('2026-12-09'))"), 864000000000)

    def test_add(self):
        self.assertEqual(ev("addDays('2026-12-09T06:53:00Z',-1,'yyyy-MM-dd')"), "2026-12-08")
        self.assertEqual(ev("addDays('2026-12-09T06:53:00Z',400,'yyyy-MM-dd')"), "2028-01-13")
        self.assertEqual(ev("addHours('2026-12-09T06:53:00Z',-26)"), "2026-12-08T04:53:00.0000000Z")
        self.assertEqual(ev("addMinutes('2026-12-09T06:53:00Z',-15,'HH:mm')"), "06:38")

    def test_utcnow_injectable(self):
        self.assertEqual(ev("utcNow()"), "2026-12-09T06:53:00.0000000Z")
        self.assertEqual(ev("utcNow('yyyy-MM-dd')"), "2026-12-09")
        self.assertEqual(ev("formatDateTime(addHours(utcNow(),-26),'yyyy-MM-dd HH')"), "2026-12-08 04")


class Accessors(unittest.TestCase):
    CTX = {
        "outputs": {"Msg": {"id": "m1", "n": None}, "L": [1, 2]},
        "body": {"Find": {"value": [{"ID": 7, "Status": {"Value": "New"}}]}, "Empty": {"value": []}},
        "variables": {"IssueKey": "ISS-0003"},
        "item": {"text": "do it"},
        "items": {"Loop": {"TaskKey": "TSK-0001"}},
        "trigger": {"body/subject": "Hi", "body": {"x": 1}},
        "actions": {"Run": {"status": "Succeeded"}},
        "results": {"Process": [{"status": "Failed"}]},
        "parameters": {"p": "v"},
    }

    def test_accessors(self):
        c = self.CTX
        self.assertEqual(evaluate("outputs('Msg')?['id']", c), "m1")
        self.assertEqual(evaluate("body('Find')?['value'][0]['ID']", c), 7)
        self.assertEqual(evaluate("first(body('Find')?['value'])?['Status']?['Value']", c), "New")
        self.assertEqual(evaluate("variables('IssueKey')", c), "ISS-0003")
        self.assertEqual(evaluate("item()?['text']", c), "do it")
        self.assertEqual(evaluate("items('Loop')?['TaskKey']", c), "TSK-0001")
        self.assertEqual(evaluate("triggerOutputs()?['body/subject']", c), "Hi")
        self.assertEqual(evaluate("triggerBody()?['x']", c), 1)
        self.assertEqual(evaluate("actions('Run')?['status']", c), "Succeeded")
        self.assertEqual(evaluate("result('Process')[0]['status']", c), "Failed")
        self.assertEqual(evaluate("parameters('p')", c), "v")
        self.assertEqual(evaluate("parameters('$authentication')", c), {})
        self.assertIn("run", evaluate("workflow()", c))

    def test_null_safe_vs_strict(self):
        c = self.CTX
        self.assertIsNone(evaluate("outputs('Msg')?['missing']", c))
        self.assertIsNone(evaluate("outputs('Msg')?['n']?['deep']", c))
        self.assertIsNone(evaluate("first(body('Empty')?['value'])?['ID']", c))
        self.assertIsNone(evaluate("outputs('L')?[5]", c))
        with self.assertRaises(ExprError):
            evaluate("outputs('Msg')['missing']", c)
        with self.assertRaises(ExprError):
            evaluate("outputs('Msg')['n']['deep']", c)
        with self.assertRaises(ExprError):
            evaluate("outputs('L')[5]", c)

    def test_missing_accessor_targets(self):
        for e in ("outputs('Nope')", "body('Nope')", "variables('Nope')", "items('Nope')", "actions('Nope')"):
            with self.assertRaises(ExprError, msg=e):
                evaluate(e, self.CTX)
        with self.assertRaises(ExprError):
            evaluate("item()", {})


class Errors(unittest.TestCase):
    def test_bad_syntax(self):
        for e in ("concat('a'", "concat('a',)", "'unterminated", "1 2", "foo", "concat('a')) ", "a#b", "x?y", ""):
            with self.assertRaises(ExprError, msg=e):
                ev(e)

    def test_unknown_function(self):
        with self.assertRaises(ExprError):
            ev("frobnicate(1)")

    def test_wrong_arity(self):
        with self.assertRaises(ExprError):
            ev("not(true,false)")
        with self.assertRaises(ExprError):
            ev("trim()")

    def test_wrong_types(self):
        for e in ("add('a',1)", "length(5)", "split(5,',')", "join('x',',')", "contains(5,1)"):
            with self.assertRaises(ExprError, msg=e):
                ev(e)


class Render(unittest.TestCase):
    CTX = {"outputs": {"A": "x", "N": None, "O": {"k": [1, 2]}, "B": True}, "now": "2026-12-09T06:53:00Z"}

    def test_single_expression_is_typed(self):
        self.assertIs(render("@equals(1,1)", self.CTX), True)
        self.assertEqual(render("@add(1,2)", self.CTX), 3)
        self.assertIsNone(render("@outputs('N')", self.CTX))
        self.assertEqual(render("@json('{}')", self.CTX), {})

    def test_interpolation_always_string(self):
        self.assertEqual(render("@{add(1,2)}", self.CTX), "3")
        self.assertEqual(render("@{outputs('B')}", self.CTX), "True")
        self.assertEqual(render("@{outputs('N')}", self.CTX), "")
        self.assertEqual(render("@{outputs('O')}", self.CTX), '{"k":[1,2]}')
        self.assertEqual(render("a @{outputs('A')} b @{add(1,1)}!", self.CTX), "a x b 2!")
        self.assertEqual(render("[Tracker Check] @{outputs('A')} | @{length(createArray(1,2))} open", self.CTX),
                         "[Tracker Check] x | 2 open")

    def test_interpolation_brace_inside_string_literal(self):
        self.assertEqual(render("v=@{string(json('{}'))}.", self.CTX), "v={}.")
        self.assertEqual(render("@{concat('}','x')}", self.CTX), "}x")

    def test_escapes_and_literals(self):
        self.assertEqual(render("@@literal", self.CTX), "@literal")
        self.assertEqual(render("plain text", self.CTX), "plain text")
        self.assertEqual(render("me@example.com", self.CTX), "me@example.com")

    def test_recursive(self):
        v = {"a": "@{outputs('A')}", "b": ["@add(1,2)", 5, None, True], "c": {"d": "@outputs('B')"}}
        self.assertEqual(render(v, self.CTX), {"a": "x", "b": [3, 5, None, True], "c": {"d": True}})

    def test_unterminated_interp(self):
        with self.assertRaises(ExprError):
            render("@{add(1,2)", self.CTX)

    def test_errors_propagate(self):
        with self.assertRaises(ExprError):
            render("@{substring('a',3,1)}", self.CTX)


# ----------------------------------------------------------------------------- REAL generated expressions
def msg_ctx(subject, from_="a@example.com", received="2026-12-09T06:53:00Z", body="hello"):
    trig = {"body/id": "AAMk1", "body/conversationId": "conv'1", "body/subject": subject, "body/from": from_,
            "body/receivedDateTime": received, "body/body": body}
    return {"trigger": trig, "now": received}


def render_msg(subject, **kw):
    c = msg_ctx(subject, **kw)
    c["outputs"] = {"Msg": render(inputs_of(PROC, "Msg"), c)}
    return c


class RealExpressions(unittest.TestCase):
    def test_msg_fields(self):
        c = render_msg("Re: Closing [ISS-0003] Invoice", from_="Bob@Example.com")
        m = c["outputs"]["Msg"]
        self.assertEqual(m["id"], "AAMk1")
        self.assertEqual(m["subject"], "Re: Closing [ISS-0003] Invoice")
        self.assertEqual(m["subjectLower"], "re: closing [iss-0003] invoice")
        self.assertEqual(m["fromLower"], "bob@example.com")
        self.assertEqual(m["tagNumber"], "0003")
        self.assertEqual(m["conversationId"], "conv'1")
        self.assertEqual(m["received"], "2026-12-09T06:53:00Z")
        self.assertEqual(m["haystack"], "re: closing [iss-0003] invoice hello")

    def test_msg_tag_none_and_last_tag(self):
        self.assertEqual(render_msg("no tag here")["outputs"]["Msg"]["tagNumber"], "NONE")
        self.assertEqual(render_msg("[ISS-1] fwd [ISS-22] x")["outputs"]["Msg"]["tagNumber"], "22")

    def test_msg_null_subject_and_body_defaults(self):
        # The frozen v1 Msg cut the body with substring(body,0,min(length(body),15000)); on the live platform that
        # FAILS for an empty body (probe 2026-12-09). The v1 snapshot must show the bug; the current build must not.
        with self.assertRaises(ExprError):
            render_msg(None, body=None)
        cur = load_flow("process_email.clientdata.json")
        c = msg_ctx(None, body=None)
        m = render(inputs_of(cur, "Msg"), c)
        self.assertEqual(m["subject"], "(no subject)")
        self.assertEqual(m["body"], "")
        self.assertEqual(m["haystack"], "(no subject) ")
        self.assertIs(m["hasAttachments"], False)

    def test_msg_body_truncated_at_15000(self):
        m = render_msg("s", body="x" * 20000)["outputs"]["Msg"]
        self.assertEqual(len(m["body"]), 15000)

    def test_cmd_kind_num_allowed(self):
        allowed = render(inputs_of(PROC, "Cmd"), render_msg("x", from_="sender@example.com"))
        self.assertIs(allowed["allowed"], True)
        cases = [
            ("[DONE TSK-0007] ok", "done", "0007"),
            ("Re: [Resolve ISS-0012]", "resolve", "0012"),
            ("[close iss-0003]", "close", "0003"),
            ("[done tsk-1][resolve iss-2]", "done", "1"),
            ("nothing here", "", ""),
            ("[done tsk-1'2]", "done", "12"),  # single quote stripped
        ]
        for subj, kind, num in cases:
            c = render_msg(subj, from_="sender@example.com")
            out = render(inputs_of(PROC, "Cmd"), c)
            self.assertEqual((out["kind"], out["num"]), (kind, num), subj)

    def test_cmd_allowed_sender(self):
        for sender, exp in (("Stranger@Evil.com", False), ("ops@example.com", True)):
            out = render(inputs_of(PROC, "Cmd"), render_msg("[done tsk-1]", from_=sender))
            self.assertIs(out["allowed"], exp, sender)

    def test_word_lists(self):
        c = render_msg("s")
        self.assertEqual(render(inputs_of(PROC, "High_hits")["from"], c)[0], "urgent")
        self.assertIn("invoice", render(inputs_of(PROC, "Cat_Billing_hits")["from"], c))

    def test_filter_expressions_escape_quote(self):
        c = render_msg("s")
        self.assertEqual(render(inputs_of(PROC, "Already_logged")["parameters"]["$filter"], c),
                         "MessageId eq 'AAMk1'")
        f = render(inputs_of(PROC, "Find_issue")["parameters"]["$filter"], c)
        self.assertEqual(f, "ConversationId eq 'conv''1' or IssueKey eq 'ISS-NONE'")

    def test_trigger_condition_tracker_check(self):
        cond = PROC["triggers"]["When_a_new_email_arrives"]["conditions"][0]["expression"]
        self.assertIs(render(cond, msg_ctx("[Tracker Check] OK")), False)
        self.assertIs(render(cond, msg_ctx("Hello")), True)
        self.assertIs(render(cond, msg_ctx(None)), True)

    def test_task_text_and_key(self):
        c = {"item": {"text": "  Send the W-9, please: ASAP.  "}, "variables": {"IssueKey": "ISS-0003"}}
        c["outputs"] = {}
        for name in ("Task_text", "Norm", "Text_key"):
            a = find_action(PROC, name)
            # the Foreach carries these names twice (Tasks_from_email); any copy renders the same
            c["outputs"][name] = render(a["inputs"], c)
        self.assertEqual(c["outputs"]["Task_text"], "Send the W-9, please: ASAP.")
        self.assertEqual(c["outputs"]["Norm"], "sendthew9please" + "asap")
        self.assertEqual(c["outputs"]["Text_key"], "ISS-0003|sendthew9pleaseasap")

    def test_issue_key_format_number(self):
        c = {"body": {"Create_issue": {"ID": 3}}}
        self.assertEqual(render(inputs_of(PROC, "Key_new")["value"], c), "ISS-0003")

    def test_decide_title_cut_to_80(self):
        c = render_msg("subject")
        c["outputs"]["AI"] = {"title": "T" * 120}
        out = render(inputs_of(PROC, "Decide")["title"], c)
        self.assertEqual(out, "T" * 80)
        c["outputs"]["AI"] = {}
        self.assertEqual(render(inputs_of(PROC, "Decide")["title"], c), "subject")

    def test_decide_priority(self):
        c = render_msg("s")
        c["body"] = {"High_hits": ["urgent"], "Find_issue": {"value": []}}
        self.assertEqual(render(inputs_of(PROC, "Decide")["priority"], c), "High")
        c["body"] = {"High_hits": [], "Find_issue": {"value": [{"Priority": {"Value": "Low"}}]}}
        self.assertEqual(render(inputs_of(PROC, "Decide")["priority"], c), "Low")
        c["body"] = {"High_hits": [], "Find_issue": {"value": []}}
        self.assertEqual(render(inputs_of(PROC, "Decide")["priority"], c), "Medium")

    def test_ai_ok_and_fallback(self):
        c = {"actions": {"Run_triage_prompt": {"status": "Succeeded"}}}
        self.assertIs(render(inputs_of(PROC, "AI_ok"), c), True)
        c = {"actions": {"Run_triage_prompt": {"status": "Failed"}}}
        self.assertIs(render(inputs_of(PROC, "AI_ok"), c), False)
        c = {"body": {"Run_triage_prompt": {}}}
        self.assertEqual(render(inputs_of(PROC, "AI"), c), {})
        so = {"title": "t"}
        c = {"body": {"Run_triage_prompt": {"responsev2": {"predictionOutput": {"structuredOutput": so}}}}}
        self.assertEqual(render(inputs_of(PROC, "AI"), c), so)

    def test_daily_check_window_expression(self):
        where = inputs_of(DAILY, "Emails_in_window")["where"]
        c = {"now": "2026-12-09T06:53:00Z"}
        rows = {
            "2026-12-09T05:00:00Z": True,   # inside (26h back .. 15 min ago)
            "2026-12-09T06:50:00Z": False,  # newer than now-15min
            "2026-12-07T00:00:00Z": False,  # older than 26h
        }
        for ts, exp in rows.items():
            c["item"] = {"receivedDateTime": ts, "subject": "Hello"}
            self.assertIs(render(where, c), exp, ts)
        c["item"] = {"receivedDateTime": "2026-12-09T05:00:00Z", "subject": "[Tracker Check] x"}
        self.assertIs(render(where, c), False)

    def test_daily_check_subject_interpolation(self):
        subj = find_action(DAILY, "Send_digest")["inputs"]["parameters"]["emailMessage/Subject"] \
            if "emailMessage/Subject" in find_action(DAILY, "Send_digest")["inputs"]["parameters"] \
            else find_action(DAILY, "Send_digest")["inputs"]["parameters"]["emailMessage"]["Subject"]
        c = {"outputs": {"Problem_count": 2}, "body": {"Open_tasks": [1, 2, 3]}}
        self.assertEqual(render(subj, c), "[Tracker Check] 2 problem(s) | 3 open task(s)")
        c["outputs"]["Problem_count"] = 0
        self.assertTrue(render(subj, c).startswith("[Tracker Check] OK - every email and task accounted for | 3"))

    def test_all_generated_expressions_use_supported_functions(self):
        """Every expression in both flows must at least parse (syntax) and use known functions."""
        from expr_eval import _Parser, FUNCTIONS

        def walk(v):
            if isinstance(v, str):
                if v.startswith("@") and not v.startswith("@@") and "@{" not in v:
                    yield v[1:]
                elif "@{" in v:
                    i = 0
                    from expr_eval import _scan_interp_end
                    while True:
                        i = v.find("@{", i)
                        if i < 0:
                            break
                        e = _scan_interp_end(v, i + 2)
                        yield v[i + 2:e]
                        i = e + 1
            elif isinstance(v, dict):
                for x in v.values():
                    yield from walk(x)
            elif isinstance(v, list):
                for x in v:
                    yield from walk(x)

        def calls(node):
            if node[0] == "call":
                yield node[1].lower()
                for a in node[2]:
                    yield from calls(a)
            elif node[0] == "idx":
                yield from calls(node[1])
                yield from calls(node[2])

        n = 0
        for flow in (PROC, DAILY):
            for e in walk(flow):
                for fn in calls(_Parser(e).parse()):
                    self.assertTrue(fn == "if" or fn in FUNCTIONS, f"{fn} in {e[:80]}")
                n += 1
        self.assertGreater(n, 100)


# ----------------------------------------------------------------------------- parity with due_date_rules.py
class DueParity(unittest.TestCase):
    RECV = "2026-12-09T06:53:00Z"

    def run_chain(self, raw, recv=None, eager=False):
        recv = recv or self.RECV
        ctx = {"item": {"due_date": raw}, "outputs": {"Msg": {"received": recv}}, "variables": {}, "now": recv}
        if eager:
            ctx["eager"] = True
        for name in ("Due_raw", "Due_shape", "Due_safe", "Due_valid", "Due"):
            ctx["outputs"][name] = render(inputs_of(PROC, name), ctx)
        return ctx["outputs"]

    def test_every_case(self):
        for raw, exp in due_date_rules.CASES:
            out = self.run_chain(raw)
            self.assertEqual(out["Due"], exp, f"{raw!r}")
            self.assertEqual(out["Due"], due_date_rules.flow_due(raw, self.RECV), f"{raw!r}")

    def test_every_case_eager_never_throws(self):
        """Strict mode evaluates both if() branches: proves 'no branch can throw'."""
        for raw, exp in due_date_rules.CASES:
            self.assertEqual(self.run_chain(raw, eager=True)["Due"], exp, f"{raw!r}")

    def test_intermediate_types(self):
        out = self.run_chain("2026-12-10")
        self.assertIs(out["Due_shape"], True)
        self.assertIs(out["Due_valid"], True)
        self.assertEqual(out["Due_safe"], "2026-12-10")
        out = self.run_chain("garbage!!!")
        self.assertIs(out["Due_shape"], False)
        self.assertEqual(out["Due_safe"], "2000-01-01")
        self.assertIsNone(out["Due"])

    def test_unicode_digits_rejected_by_flow(self):
        # The flow checks digits against '0123456789'. (due_date_rules.flow_due uses str.isdigit, which would
        # ACCEPT Arabic-Indic digits - a known divergence in the Python mirror, not in the flow.)
        self.assertIsNone(self.run_chain("\u0662\u0660\u0662\u0666-\u0661\u0662-\u0661\u0660")["Due"])

    def test_other_received_dates_match_python(self):
        extra = ["2026-02-28", "2028-02-29", "2027-02-29", "2026-06-31", "2026-12-31", "2028-01-12", "2028-01-14",
                 "0000-00-00", "9999-99-99", "2026-1-1 "]
        for recv in ("2026-12-09T06:53:00Z", "2027-02-27T23:59:59Z", "2028-02-28T00:00:00Z"):
            for raw in extra + [c[0] for c in due_date_rules.CASES]:
                self.assertEqual(self.run_chain(raw, recv)["Due"], due_date_rules.flow_due(raw, recv), f"{raw!r} {recv}")


if __name__ == "__main__":
    unittest.main(verbosity=1)
