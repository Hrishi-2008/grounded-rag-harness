"""Opt-in with python -m component_e.tests.properties and Hypothesis."""

import json
from dataclasses import asdict, replace
from importlib import import_module
from unittest import TestCase
from unittest.mock import Mock

from component_e.contracts import HarnessError
from component_e.ingestion import from_document
from component_e.rails import DEFAULT_RAILS as rails
from component_e.sources import Citation, resolve

from .test_compatibility import GRANT, USER, document, source


def main() -> None:
    h = import_module("hypothesis")
    st = import_module("hypothesis.strategies")

    def verify(text: str, i: int, j: int) -> None:
        s = source("txt", text)
        t = TestCase()
        t.assertEqual(
            Citation.read(json.loads(json.dumps(asdict(s.citation())))), s.citation()
        )
        if not 0 <= i < j <= len(text):
            with t.assertRaises(HarnessError):
                s.citation(i, j)
        if not (1 <= i <= 2 and 2 <= j <= 3):
            with t.assertRaises(HarnessError):
                from_document(document("csv"), GRANT, "x", ("b1",), cell=(i, j))
        old = source()
        for current in [
            replace(old, authorization_revision=str(i)),
            replace(old, representation_id=str(j)),
        ]:
            with t.assertRaises(HarnessError):
                resolve(USER, old.citation(), Mock(return_value=current), rails)

    h.settings(max_examples=200, derandomize=True, deadline=None)(
        h.given(st.text(min_size=1), st.integers(-5, 30), st.integers(-5, 30))(verify)
    )()


if __name__ == "__main__":
    main()
