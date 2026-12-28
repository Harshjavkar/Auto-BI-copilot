"""A fake model provider for the browser tests, on port 8099. Answers by keywords in the question."""

import json
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "verification" / "phase3"))

from fake_llm import FakeLLM, answer, http_error, raw, slow  # noqa: E402

COUNT = 'SELECT region, COUNT(*) AS orders FROM orders WHERE region IS NOT NULL GROUP BY region ORDER BY region'


def reply(call):
    text = call.texts()[-1][1]
    if "<<<FINDINGS" in text:
        found = json.loads(text.split("\n")[1])
        texts = [{"id": f["id"], "text": "Reworded finding."} for f in found]
        texts[0]["text"] = "This finding is worth 987654."
        return raw(json.dumps({"insights": texts}))
    question = text.split("<<<QUESTION\n")[-1].split("\nQUESTION>>>")[0].lower()
    if "slow" in question:
        return slow(20)
    if "outage" in question:
        return http_error(503)
    if "nonsense" in question:
        return raw("I cannot answer that.")
    if "invented" in question:
        return answer(COUNT, "There are 987654 orders.", None)
    if "email" in question:
        return answer("SELECT order_id, customer_email FROM orders ORDER BY order_id LIMIT 5",
                      "Lists customer emails.", None)
    if "month" in question:
        return answer("SELECT strftime(order_date, '%Y-%m') AS month, SUM(quantity) AS units "
                      "FROM orders GROUP BY month ORDER BY month",
                      "Adds up quantity for each month.", {"type": "line", "x": "month", "y": "units"})
    if "shops" in question:
        return answer("SELECT shop, COUNT(*) AS n FROM orders GROUP BY shop ORDER BY n DESC, shop",
                      "Counts rows per shop.", {"type": "bar", "x": "shop", "y": "n"})
    if "hostile" in question:
        schema = call.texts()[1][1]
        table = re.search(r"^table (\S+)", schema, re.M).group(1)
        first = re.search(r"^  column (.+): VARCHAR", schema, re.M).group(1)
        return answer(f'SELECT "{first}", SUM(n) AS "<b>total</b>" FROM {table} GROUP BY 1 ORDER BY 1',
                      "Adds up n for each value.",
                      {"type": "bar", "x": first, "y": "<b>total</b>"})
    return answer(COUNT, "Counts the orders in each region.",
                  {"type": "bar", "x": "region", "y": "orders"})


FakeLLM("e2e", port=8099).script_fn(reply)
threading.Event().wait()
