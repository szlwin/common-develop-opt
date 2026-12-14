"""Small, deterministic order list for the installed-skill exercise."""


def page(rows, shop, previous, status, number):
    visible = [row["id"] for row in rows if row["shop"] == shop and
               (not status or row["status"] == status)]
    start = (number - 1) * 2
    return visible[start:start + 2]
