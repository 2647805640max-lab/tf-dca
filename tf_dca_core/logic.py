# -*- coding: utf-8 -*-
"""TF-DCA 真值函数逻辑层（维特根斯坦式，Kleene 三值，2026-12-31）。

三值：T / F / U（U=未决）。X/冲突**不进入**真值函数 —— atom_value 一律映射为 U。

契约见 docs/COMPILER-SPEC-20261231.md 第 2 节：
  · atom_value(assessment)：verified+supported → T；verified+opposed → F；其它 → U。
  · parse_formula(text) → AST；evaluate_formula(expr, atoms)；truth_table(...)。
  · AST：{"and":[ast,...]} / {"or":[...]} / {"not":ast} / {"implies":[a,b]} /
    {"iff":[a,b]}，叶子是字符串 id（标识符 [A-Za-z0-9_.-]+）。
  · Kleene：NOT U=U；AND 遇 F 即 F、全 T 才 T、否则 U；OR 遇 T 即 T、全 F 才 F、
    否则 U；IMPLIES = OR(NOT a, b)；IFF 两边同 T 或同 F 才 T，一 T 一 F 为 F，否则 U。

文法与取舍（规格未规定处按通常约定，测试锁定）：
  · 关键字 AND OR NOT IMPLIES IFF **大写**且区分大小写；小写 "and" 是合法标识符。
  · 优先级（低→高）：IFF < IMPLIES < OR < AND < NOT < 括号/原子。
  · IMPLIES 右结合（A IMPLIES B IMPLIES C = A IMPLIES (B IMPLIES C)）；
    AND/OR/IFF 左结合；同层 AND/OR 链在 AST 里合并成 n 元列表。
  · 缺原子值 → U；原子值非法（非 "T"/"F"/"U"）也按 U（bool True/False 视作 T/F）。
  · truth_table：赋值顺序按 atom_ids 的字典序（第一个原子变化最慢，最后一个最快）；
    公式引用了 atom_ids 之外的原子 → ValueError（保证每行 result 必为 T/F）；
    atom_ids 重复/非法 → ValueError；原子数 > 10 → ValueError。
  · 未知操作符、坏 AST、坏公式串 → ValueError。

用法：
    from tf_dca_core import logic
    logic.atom_value({"verification_status": "verified", "evidence_status": "supported"})  # "T"
    logic.evaluate_formula("P1 AND NOT P2", {"P1": "T", "P2": "T"})                      # "F"
    logic.truth_table("P1 IMPLIES P2", ["P1", "P2"])
"""
import itertools
import re

#: 真值三值
T, F, U = "T", "F", "U"
TRUTH_VALUES = (T, F, U)

_KEYWORDS = ("AND", "OR", "NOT", "IMPLIES", "IFF")
_BINARY_OPS = ("and", "or", "implies", "iff")
_IDENT_RE = re.compile(r"[A-Za-z0-9_.-]+")
_MAX_TABLE_ATOMS = 10


# ---------------------------------------------------------------- 原子真值

def atom_value(assessment):
    """评估结果 → 原子真值。

    只有「已核验」且证据方向明确、且未过期才算 T/F：
      verification_status == "verified" 且 evidence_status == "supported" → T
      verification_status == "verified" 且 evidence_status == "opposed"   → F
      其它（conflicted / unknown / supported / opposed 未核验 / 过期 / 非 dict）→ U
    X（冲突）不进真值函数：conflicted 无论是否 verified 都是 U。

    规格第 2/3 节的词汇调和（已报备 lead）：
      · 第 3 节规定「仅已核验支持」的 evidence_status 是 "verified"，而第 2 节
        写的 T 条件是 evidence_status == "supported"。两者都视为已核验支持 →
        T（"supported" 按第 2 节字面，"verified" 按第 3 节产出）。
      · 第 2 节括注「过期 → U」：temporal_status == "expired" 或 truth_status
        == "S" 时即使已核验支持也给 U。未来（future）规格未列入，不额外降级。
    """
    if not isinstance(assessment, dict):
        return U
    if assessment.get("verification_status") != "verified":
        return U
    if assessment.get("temporal_status") == "expired" or assessment.get("truth_status") == "S":
        return U
    es = assessment.get("evidence_status")
    if es in ("supported", "verified"):
        return T
    if es == "opposed":
        return F
    return U


def _tri(value):
    """把原子值归一成 T/F/U；非法值按 U。"""
    if value is True:
        return T
    if value is False:
        return F
    if isinstance(value, str):
        u = value.strip().upper()
        if u == T:
            return T
        if u == F:
            return F
    return U


def _atom(atom_id, atoms):
    if not isinstance(atoms, dict) or atom_id not in atoms:
        return U
    return _tri(atoms.get(atom_id))


# ---------------------------------------------------------------- Kleene 真值函数

def _k_not(a):
    if a == T:
        return F
    if a == F:
        return T
    return U


def _k_and(a, b):
    if a == F or b == F:
        return F
    if a == T and b == T:
        return T
    return U


def _k_or(a, b):
    if a == T or b == T:
        return T
    if a == F and b == F:
        return F
    return U


def _k_iff(a, b):
    if a in (T, F) and b in (T, F):
        return T if a == b else F
    return U


# ---------------------------------------------------------------- 解析

def _tokenize(text):
    if not isinstance(text, str):
        raise ValueError("formula must be a string")
    toks = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            toks.append(("LPAR", ch))
            i += 1
            continue
        if ch == ")":
            toks.append(("RPAR", ch))
            i += 1
            continue
        m = _IDENT_RE.match(text, i)
        if not m:
            raise ValueError("unexpected character %r at position %d" % (ch, i))
        word = m.group(0)
        if word in _KEYWORDS:
            toks.append((word, word))
        else:
            toks.append(("ID", word))
        i = m.end()
    return toks


class _Parser(object):
    """递归下降：IFF < IMPLIES < OR < AND < NOT < 原子/括号。"""

    def __init__(self, toks):
        self.toks = toks
        self.pos = 0

    def peek(self):
        if self.pos < len(self.toks):
            return self.toks[self.pos][0]
        return None

    def _unexpected(self):
        if self.pos >= len(self.toks):
            return ValueError("unexpected end of formula")
        return ValueError("unexpected token %r" % (self.toks[self.pos][1],))

    def parse(self):
        if not self.toks:
            raise ValueError("empty formula")
        node = self.parse_iff()
        if self.pos != len(self.toks):
            raise self._unexpected()
        return node

    def parse_iff(self):
        node = self.parse_implies()
        while self.peek() == "IFF":
            self.pos += 1
            node = {"iff": [node, self.parse_implies()]}
        return node

    def parse_implies(self):
        node = self.parse_or()
        if self.peek() == "IMPLIES":
            self.pos += 1
            node = {"implies": [node, self.parse_implies()]}   # 右结合
        return node

    def parse_or(self):
        items = [self.parse_and()]
        while self.peek() == "OR":
            self.pos += 1
            items.append(self.parse_and())
        return items[0] if len(items) == 1 else {"or": items}

    def parse_and(self):
        items = [self.parse_not()]
        while self.peek() == "AND":
            self.pos += 1
            items.append(self.parse_not())
        return items[0] if len(items) == 1 else {"and": items}

    def parse_not(self):
        if self.peek() == "NOT":
            self.pos += 1
            return {"not": self.parse_not()}
        return self.parse_atom()

    def parse_atom(self):
        k = self.peek()
        if k == "ID":
            tok = self.toks[self.pos][1]
            self.pos += 1
            return tok
        if k == "LPAR":
            self.pos += 1
            node = self.parse_iff()
            if self.peek() != "RPAR":
                if self.pos >= len(self.toks):
                    raise ValueError("missing closing parenthesis")
                raise self._unexpected()
            self.pos += 1
            return node
        raise self._unexpected()


def parse_formula(text):
    """把公式串解析成 AST；坏输入（空串/缺操作数/括号不配对/非法字符/多余记号）
    抛 ValueError。叶子是标识符字符串；复合节点是单键 dict。"""
    return _Parser(_tokenize(text)).parse()


# ---------------------------------------------------------------- 求值

def _eval_node(node, atoms):
    if isinstance(node, str):
        return _atom(node, atoms)
    if isinstance(node, dict):
        if len(node) != 1:
            raise ValueError("formula node must have exactly one operator")
        op, arg = next(iter(node.items()))
        if op == "not":
            return _k_not(_eval_node(arg, atoms))
        if op in ("and", "or"):
            if not isinstance(arg, (list, tuple)) or not arg:
                raise ValueError("%s expects a non-empty list" % op)
            vals = [_eval_node(x, atoms) for x in arg]
            if op == "and":
                if F in vals:
                    return F
                return T if all(v == T for v in vals) else U
            if T in vals:
                return T
            return F if all(v == F for v in vals) else U
        if op in ("implies", "iff"):
            if not isinstance(arg, (list, tuple)) or len(arg) != 2:
                raise ValueError("%s expects a 2-element list" % op)
            a = _eval_node(arg[0], atoms)
            b = _eval_node(arg[1], atoms)
            if op == "implies":
                return _k_or(_k_not(a), b)
            return _k_iff(a, b)
        raise ValueError("unknown operator %r" % (op,))
    raise ValueError("bad formula node %r" % (node,))


def evaluate_formula(expr, atoms):
    """三值求值。expr 为公式串或 AST；atoms: id → "T"|"F"|"U"。

    缺原子按 U；未知操作符/坏 AST/坏公式串抛 ValueError。
    """
    if isinstance(expr, str):
        node = parse_formula(expr)
    else:
        node = expr
    return _eval_node(node, atoms if isinstance(atoms, dict) else {})


# ---------------------------------------------------------------- 真值表

def _collect_atoms(node, out):
    """收集 AST 用到的原子，并顺带校验 AST 形状（与 _eval_node 同规则）。"""
    if isinstance(node, str):
        out.add(node)
        return
    if not isinstance(node, dict) or len(node) != 1:
        raise ValueError("bad formula node %r" % (node,))
    op, arg = next(iter(node.items()))
    if op == "not":
        _collect_atoms(arg, out)
        return
    if op in ("and", "or"):
        if not isinstance(arg, (list, tuple)) or not arg:
            raise ValueError("%s expects a non-empty list" % op)
        for x in arg:
            _collect_atoms(x, out)
        return
    if op in ("implies", "iff"):
        if not isinstance(arg, (list, tuple)) or len(arg) != 2:
            raise ValueError("%s expects a 2-element list" % op)
        for x in arg:
            _collect_atoms(x, out)
        return
    raise ValueError("unknown operator %r" % (op,))


def truth_table(text_or_ast, atom_ids):
    """经典二值真值表：每个赋值一行 {"values": {id: T/F}, "result": T/F}。

    行序：itertools.product(("T", "F"), repeat=n) —— 第一个原子变化最慢。
    atom_ids 必须覆盖公式里用到的全部原子（否则 ValueError）；重复/非法 id →
    ValueError；原子数 > 10 → ValueError（防爆）。
    """
    if isinstance(text_or_ast, str):
        ast = parse_formula(text_or_ast)
    else:
        ast = text_or_ast
    if not isinstance(atom_ids, (list, tuple)):
        raise ValueError("atom_ids must be a list")
    ids = list(atom_ids)
    seen = set()
    for a in ids:
        if not isinstance(a, str) or not a.strip() or a in seen:
            raise ValueError("bad atom id %r" % (a,))
        seen.add(a)
    if len(ids) > _MAX_TABLE_ATOMS:
        raise ValueError("too many atoms (%d > %d)" % (len(ids), _MAX_TABLE_ATOMS))
    used = set()
    _collect_atoms(ast, used)
    missing = sorted(used - seen)
    if missing:
        raise ValueError("atoms not in atom_ids: %s" % ", ".join(missing))
    rows = []
    for combo in itertools.product((T, F), repeat=len(ids)):
        assignment = dict(zip(ids, combo))
        rows.append({"values": dict(assignment),
                     "result": _eval_node(ast, assignment)})
    return rows


__all__ = ["T", "F", "U", "TRUTH_VALUES", "atom_value", "evaluate_formula",
           "parse_formula", "truth_table"]
