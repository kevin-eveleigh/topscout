"""Decision tree: every node, solved or inherited, is exact against brute force."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
from test_draft_properties import all_squads, brute_force, problems

from engine.scoring import squad_value
from engine.tree import EXCLUDE, INCLUDE, DecisionTree


def expected(problem, decisions):
    locks = problem.locks | {p for p, k in decisions if k == INCLUDE}
    excludes = problem.excludes | {p for p, k in decisions if k == EXCLUDE}
    if locks & excludes:
        return None
    return brute_force(problem.pool, problem.ruleset, problem.budget, locks, excludes)


@st.composite
def trees(draw, rules):
    problem = draw(problems(rules))
    ids = [p.id for p in problem.pool.players]
    candidates = draw(st.lists(st.sampled_from(ids), max_size=3, unique=True))
    return problem, candidates


@settings(max_examples=25)
@given(st.data())
def test_every_node_of_a_built_tree_is_exact(rules, data):
    problem, candidates = data.draw(trees(rules))
    tree = DecisionTree(problem)
    tree.build(2, include_candidates=candidates)
    for key, node in tree.nodes.items():
        want = expected(problem, key)
        got = None if node.solution is None else node.solution.units
        assert got == want, (sorted(key), node.source)
        if node.solution is not None:
            assert all((p in node.solution.squad) == bool(k) for p, k in key)


@settings(max_examples=25)
@given(st.data())
def test_lookups_are_exact_whatever_is_cached(rules, data):
    """Random decision sets after a depth-1 build: free hits and fresh solves both exact."""
    problem, candidates = data.draw(trees(rules))
    tree = DecisionTree(problem)
    tree.build(1, include_candidates=candidates)
    free = [p.id for p in problem.pool.players if p.id not in problem.locks | problem.excludes]
    picks = data.draw(st.lists(st.sampled_from(free), max_size=3, unique=True))
    decisions = frozenset((p, data.draw(st.sampled_from([INCLUDE, EXCLUDE]))) for p in picks)
    node = tree.get(decisions)
    want = expected(problem, decisions)
    assert (None if node.solution is None else node.solution.units) == want


@settings(max_examples=20)
@given(st.data())
def test_decision_order_does_not_matter(rules, data):
    problem, _ = data.draw(trees(rules))
    tree = DecisionTree(problem)
    root = tree.get(frozenset())
    if root.solution is None or len(root.solution.squad) < 2:
        return
    a, b = root.solution.squad[:2]
    first = tree.get({(a, EXCLUDE), (b, EXCLUDE)})
    tree_rev = DecisionTree(problem)
    tree_rev.get(frozenset())
    second = tree_rev.get({(b, EXCLUDE), (a, EXCLUDE)})
    assert (first.solution is None) == (second.solution is None)
    if first.solution is not None:
        assert first.solution.units == second.solution.units


@settings(max_examples=25)
@given(st.data())
def test_best_child_of_the_root_is_the_second_best_squad(rules, data):
    """Lawler/Yen: excluding each root player in turn finds the true second-best squad."""
    problem, _ = data.draw(trees(rules))
    tree = DecisionTree(problem)
    tree.build(1)
    root = tree.cached(frozenset())
    if root is None or root.solution is None:
        return
    kids = [
        tree.nodes[key].solution.units
        for key in tree.children(root)
        if tree.nodes[key].solution is not None
    ]
    others = [
        squad_value(problem.pool, problem.ruleset, s)[0]
        for s in all_squads(
            problem.pool, problem.ruleset, problem.budget, problem.locks, problem.excludes
        )
        if s != root.solution.squad
    ]
    if not others:
        assert not kids
        return
    assert max(kids) == max(others)
