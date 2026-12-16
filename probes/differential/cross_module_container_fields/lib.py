# SPDX-License-Identifier: Apache-2.0
"""The container-nested shape of the probe: Row is named only inside the
list element type of Catalog.rows. See __main__.py for the contract.
"""


class Row:
    name: str
    url: str

    def __init__(self, name: str, url: str) -> None:
        self.name = name
        self.url = url


class Catalog:
    rows: list[Row]

    def __init__(self) -> None:
        self.rows = []


def load_catalog() -> Catalog:
    cat = Catalog()
    cat.rows.append(Row("GitHub", "https://github.com"))
    return cat
