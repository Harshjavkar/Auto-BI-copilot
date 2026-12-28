"""30 fixed questions with gold SQL. Written before any model was measured on them.

Do not change a question, its gold SQL or the prompts because of a result. Every gold answer is
also computed a second way, with pandas, in ``CHECKS``; ``test_evaluation.py`` compares the two.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Question:
    id: str
    dataset: str  # orders (CSV), shop (SQLite, three tables), energy (CSV)
    level: str  # easy: one table, one step. medium: grouping or filters. hard: joins or nesting
    text: str
    sql: str
    ordered: bool = False  # the order of the rows is part of the answer


def _q(*args, **kwargs) -> Question:
    return Question(*args, **kwargs)


_REVENUE = "s.quantity * p.unit_price"

QUESTIONS = [
    # --- orders.csv (DuckDB) ---
    _q("o01", "orders", "easy", "How many rows are in the table?",
       "SELECT COUNT(*) FROM orders"),
    _q("o02", "orders", "easy", "What is the average quantity?",
       "SELECT AVG(quantity) FROM orders"),
    _q("o03", "orders", "easy", "How many orders have no region?",
       "SELECT COUNT(*) FROM orders WHERE region IS NULL"),
    _q("o04", "orders", "medium",
       "How many rows are there for each region? Leave out rows without a region.",
       "SELECT region, COUNT(*) FROM orders WHERE region IS NOT NULL GROUP BY region"),
    _q("o05", "orders", "medium",
       "How many rows are there per category, treating upper and lower case as the same? "
       "Show the category in lower case.",
       "SELECT LOWER(category), COUNT(*) FROM orders GROUP BY 1"),
    _q("o06", "orders", "medium",
       "What is the total quantity per month? Show the month as YYYY-MM, oldest first.",
       "SELECT strftime(order_date, '%Y-%m'), SUM(quantity) FROM orders GROUP BY 1 ORDER BY 1",
       ordered=True),
    _q("o07", "orders", "medium",
       "What are the 5 largest values of amount_text, largest first? Show only the amounts.",
       "SELECT amount_text FROM orders ORDER BY amount_text DESC NULLS LAST LIMIT 5", ordered=True),
    _q("o08", "orders", "medium",
       "What is the total amount_text of rows with region North and quantity above 5?",
       "SELECT SUM(amount_text) FROM orders WHERE region = 'North' AND quantity > 5"),
    _q("o09", "orders", "hard", "Which order_id values appear more than once?",
       "SELECT order_id FROM orders GROUP BY order_id HAVING COUNT(*) > 1"),
    _q("o10", "orders", "hard",
       "For each region, which month (YYYY-MM) has the highest total amount_text? "
       "Leave out rows without a region. Show the region, the month and the total.",
       """WITH t AS (SELECT region, strftime(order_date, '%Y-%m') AS month, SUM(amount_text) AS total
            FROM orders WHERE region IS NOT NULL GROUP BY 1, 2)
          SELECT region, month, total FROM t
          QUALIFY ROW_NUMBER() OVER (PARTITION BY region ORDER BY total DESC) = 1"""),
    # --- shop.db (SQLite: customers, products, sales) ---
    _q("s01", "shop", "easy", "How many customers are there?", "SELECT COUNT(*) FROM customers"),
    _q("s02", "shop", "easy", "What is the most expensive product? Show its name and unit price.",
       "SELECT product_name, unit_price FROM products ORDER BY unit_price DESC LIMIT 1"),
    _q("s03", "shop", "easy", "How many sales have no discount value recorded?",
       "SELECT COUNT(*) FROM sales WHERE discount_pct IS NULL"),
    _q("s04", "shop", "medium", "How many customers are there in each city?",
       "SELECT city, COUNT(*) FROM customers GROUP BY city"),
    _q("s05", "shop", "medium",
       "How many units were sold in each month of 2024? Show the month as YYYY-MM, oldest first.",
       "SELECT strftime('%Y-%m', sold_on), SUM(quantity) FROM sales "
       "WHERE sold_on >= '2024-01-01' AND sold_on < '2025-01-01' GROUP BY 1 ORDER BY 1",
       ordered=True),
    _q("s06", "shop", "hard",
       "What is the revenue per product category, before discounts? Revenue is quantity times "
       "unit price.",
       f"SELECT p.category, SUM({_REVENUE}) FROM sales s JOIN products p USING (product_id) "
       "GROUP BY p.category"),
    _q("s07", "shop", "hard", "Which products were never sold? Show the product names.",
       "SELECT product_name FROM products WHERE product_id NOT IN (SELECT product_id FROM sales)"),
    _q("s08", "shop", "hard",
       "Who are the top 3 customers by revenue before discounts (quantity times unit price)? "
       "Show the customer_id and the revenue, highest first.",
       f"SELECT s.customer_id, SUM({_REVENUE}) AS r FROM sales s JOIN products p USING (product_id) "
       "GROUP BY 1 ORDER BY r DESC LIMIT 3", ordered=True),
    _q("s09", "shop", "hard",
       "What is the total revenue after discounts? Revenue is quantity times unit price, reduced "
       "by discount_pct percent. Treat a missing discount as 0.",
       f"SELECT SUM({_REVENUE} * (1 - COALESCE(s.discount_pct, 0) / 100.0)) "
       "FROM sales s JOIN products p USING (product_id)"),
    _q("s10", "shop", "hard",
       "How many customers in each segment never bought anything? Leave out segments with none.",
       "SELECT segment, COUNT(*) FROM customers WHERE customer_id NOT IN "
       "(SELECT customer_id FROM sales) GROUP BY segment"),
    # --- energy.csv (DuckDB) ---
    _q("e01", "energy", "easy", "What is the highest temperature_c?",
       "SELECT MAX(temperature_c) FROM energy"),
    _q("e02", "energy", "easy", "Which sites are in the data?", "SELECT DISTINCT site FROM energy"),
    _q("e03", "energy", "easy", "How many readings have no kwh value?",
       "SELECT COUNT(*) FROM energy WHERE kwh IS NULL"),
    _q("e04", "energy", "medium",
       "What is the average kwh per site? Show the highest average first.",
       "SELECT site, AVG(kwh) AS a FROM energy GROUP BY site ORDER BY a DESC", ordered=True),
    _q("e05", "energy", "medium",
       "How do total kwh compare between holidays and other days? Show is_holiday and the total.",
       "SELECT is_holiday, SUM(kwh) FROM energy GROUP BY is_holiday"),
    _q("e06", "energy", "medium",
       "What is the total kwh of site Mill in each quarter of 2024? Show the quarter as a number "
       "from 1 to 4, in order.",
       "SELECT QUARTER(reading_date), SUM(kwh) FROM energy WHERE site = 'Mill' "
       "AND YEAR(reading_date) = 2024 GROUP BY 1 ORDER BY 1", ordered=True),
    _q("e07", "energy", "medium", "On how many different days was temperature_c above 25?",
       "SELECT COUNT(DISTINCT reading_date) FROM energy WHERE temperature_c > 25"),
    _q("e08", "energy", "hard",
       "What percentage of all kwh does each site use? Give a percentage from 0 to 100.",
       "SELECT site, 100.0 * SUM(kwh) / (SELECT SUM(kwh) FROM energy) FROM energy GROUP BY site"),
    _q("e09", "energy", "hard",
       "On which date was the total kwh of all sites highest? Show the date and the total.",
       "SELECT reading_date, SUM(kwh) AS t FROM energy GROUP BY 1 ORDER BY t DESC LIMIT 1"),
    _q("e10", "energy", "hard",
       "For site Harbor, what was the change in total kwh from each month to the next in 2024? "
       "Show the month as YYYY-MM and the change, from February to December, in order.",
       """WITH m AS (SELECT strftime(reading_date, '%Y-%m') AS month, SUM(kwh) AS t FROM energy
            WHERE site = 'Harbor' GROUP BY 1)
          SELECT * FROM (SELECT month, t - LAG(t) OVER (ORDER BY month) AS change FROM m)
          WHERE change IS NOT NULL ORDER BY month""", ordered=True),
]


def _pairs(series) -> list[list]:
    return [[k, v] for k, v in series.items()]


def _shop(d):
    joined = d["sales"].merge(d["products"], on="product_id")
    joined["revenue"] = joined.quantity * joined.unit_price
    return joined


def _best_month(o):
    totals = o.dropna(subset=["region"]).assign(m=o.order_date.str[:7])
    totals = totals.groupby(["region", "m"]).amount_text.sum()
    return [[r, totals[r].idxmax(), totals[r].max()] for r in totals.index.levels[0]]


def _harbor(e):
    totals = e[e.site == "Harbor"].groupby(e.reading_date.str[:7]).kwh.sum()
    return _pairs(totals.diff().dropna())


# The same answers from pandas, without SQL. ``d`` maps table names to data frames.
CHECKS = {
    "o01": lambda d: [[len(d["orders"])]],
    "o02": lambda d: [[d["orders"].quantity.mean()]],
    "o03": lambda d: [[int(d["orders"].region.isna().sum())]],
    "o04": lambda d: _pairs(d["orders"].region.value_counts()),
    "o05": lambda d: _pairs(d["orders"].category.str.lower().value_counts()),
    "o06": lambda d: _pairs(d["orders"].groupby(d["orders"].order_date.str[:7]).quantity.sum()),
    "o07": lambda d: [[v] for v in d["orders"].amount_text.nlargest(5)],
    "o08": lambda d: [[d["orders"].query("region == 'North' and quantity > 5").amount_text.sum()]],
    "o09": lambda d: [[v] for v in d["orders"].order_id[d["orders"].order_id.duplicated()].unique()],
    "o10": lambda d: _best_month(d["orders"]),
    "s01": lambda d: [[len(d["customers"])]],
    "s02": lambda d: d["products"].nlargest(1, "unit_price")[["product_name", "unit_price"]].values.tolist(),
    "s03": lambda d: [[int(d["sales"].discount_pct.isna().sum())]],
    "s04": lambda d: _pairs(d["customers"].city.value_counts()),
    "s05": lambda d: _pairs(d["sales"].groupby(d["sales"].sold_on.str[:7]).quantity.sum()),
    "s06": lambda d: _pairs(_shop(d).groupby("category").revenue.sum()),
    "s07": lambda d: [
        [n] for n in d["products"].product_name[~d["products"].product_id.isin(d["sales"].product_id)]
    ],
    "s08": lambda d: _pairs(_shop(d).groupby("customer_id").revenue.sum().nlargest(3)),
    "s09": lambda d: [[(_shop(d).revenue * (1 - _shop(d).discount_pct.fillna(0) / 100)).sum()]],
    "s10": lambda d: _pairs(
        d["customers"][~d["customers"].customer_id.isin(d["sales"].customer_id)].segment.value_counts()
    ),
    "e01": lambda d: [[d["energy"].temperature_c.max()]],
    "e02": lambda d: [[s] for s in d["energy"].site.unique()],
    "e03": lambda d: [[int(d["energy"].kwh.isna().sum())]],
    "e04": lambda d: _pairs(d["energy"].groupby("site").kwh.mean().sort_values(ascending=False)),
    "e05": lambda d: _pairs(d["energy"].groupby("is_holiday").kwh.sum()),
    "e06": lambda d: _pairs(
        d["energy"][d["energy"].site == "Mill"]
        .groupby((d["energy"].reading_date.str[5:7].astype(int) + 2) // 3).kwh.sum()
    ),
    "e07": lambda d: [[d["energy"][d["energy"].temperature_c > 25].reading_date.nunique()]],
    "e08": lambda d: _pairs(d["energy"].groupby("site").kwh.sum() / d["energy"].kwh.sum() * 100),
    "e09": lambda d: _pairs(d["energy"].groupby("reading_date").kwh.sum().nlargest(1)),
    "e10": lambda d: _harbor(d["energy"]),
}
