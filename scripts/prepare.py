"""Extract just the pure payment feature function. Never run the notebook's setup cells."""

import ast
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
notebook = json.loads(
    (root / "upstream/churnguard-ai/churnguard_ai.ipynb").read_text(encoding="utf8")
)
(source,) = [
    "".join(cell["source"])
    for cell in notebook["cells"]
    if cell["cell_type"] == "code"
    and any(
        line.startswith("def engineer_payment_features(") for line in cell["source"]
    )
]
(function,) = [
    n
    for n in ast.parse(source).body
    if isinstance(n, ast.FunctionDef) and n.name == "engineer_payment_features"
]
# Bind the observation date to the requested snapshot instead of the machine clock.
body = ast.get_source_segment(source, function).replace(
    "payment_df: pd.DataFrame,", "payment_df: pd.DataFrame, as_of,"
)
body = body.replace("date.today()", "as_of")
target = root / ".bridge/churnguard.py"
target.parent.mkdir(exist_ok=True)
target.write_text(
    "import pandas as pd\nfrom datetime import timedelta\n" + body, encoding="utf8"
)
