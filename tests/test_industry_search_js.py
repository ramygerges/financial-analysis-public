"""
How the Company Screener's Industry box ranks industries against what is typed
(static/js/industry-search.js) - run under Node, which the Tailwind build needs
anyway, and skipped where it is missing.

Each case is a query and the industries it should offer, best first, with the
letters that matched in brackets.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "static" / "js" / "industry-search.js"

INDUSTRIES = [
    ["Agricultural Inputs", 32],
    ["Agricultural - Machinery", 55],
    ["Banks - Regional", 446],
    ["Hardware, Equipment & Parts", 90],
    ["Internet Software/Services", 1],
    ["Oil & Gas Drilling", 40],
    ["Oil & Gas Integrated", 60],
    ["Semiconductors", 200],
    ["Shell Companies", 300],
    ["Software - Application", 463],
    ["Software - Infrastructure", 237],
]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")


def offered(query: str) -> list[str]:
    program = f"""
        const {{ rankIndustries }} = require({json.dumps(str(SCRIPT))});
        const options = {json.dumps(INDUSTRIES)}.map(([name, count]) => ({{ name, count }}));
        const ranked = rankIndustries(options, {json.dumps(query)});
        console.log(JSON.stringify(ranked.map((m) => m.parts.map((p) => p.hit ? `[${{p.text}}]` : p.text).join(''))));
    """
    result = subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    "query, expected",
    [
        # 1. The name starts with it - whatever the case.
        ("soft", ["[Soft]ware - Application", "[Soft]ware - Infrastructure", "Internet [Soft]ware/Services"]),
        ("SEMI", ["[Semi]conductors"]),
        # 2. Each word typed starts a word of the name, in any order.
        ("agri inp", ["[Agri]cultural [Inp]uts"]),
        ("reg bank", ["[Bank]s - [Reg]ional"]),
        ("oil gas", ["[Oil] & [Gas] Drilling", "[Oil] & [Gas] Integrated"]),
        # 3. It appears in the name.
        ("ware", ["Hard[ware], Equipment & Parts", "Soft[ware] - Application", "Soft[ware] - Infrastructure", "Internet Soft[ware]/Services"]),
        # 4. Its letters in order, each word typed from a word start - only when
        #    nothing matches better.
        ("sw app", ["[S]oft[w]are - [App]lication"]),
        ("sofware", ["[Sof]t[ware] - Application", "[Sof]t[ware] - Infrastructure", "Internet [Sof]t[ware]/Services"]),
        # Nothing at all.
        ("xyzq", []),
    ],
)
def test_ranking(query, expected):
    assert offered(query) == expected


def test_the_loose_match_does_not_pad_out_a_good_one():
    # "semi" is in Shell Companies letter by letter, but Semiconductors starts with it.
    assert "Shell Companies" not in "".join(offered("semi"))
