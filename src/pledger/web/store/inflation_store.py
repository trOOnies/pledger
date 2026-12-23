"""inflation_store.py: the monthly inflation of the base currency, in the base currency CSV."""

from __future__ import annotations

import csv
import io

from pandas import Period

from pledger.models import ESTIMATED, INFLATION_COLUMN, parse_month
from pledger.web.store.base_store import StoreBase
from pledger.web.store.common import LedgerDataError, _parse_number
from pledger.web.store.currency_store import value_text


class InflationStore(StoreBase):
    """Sets the monthly inflation of the base currency."""

    def save_inflation(self, month: str, value: str | float = "") -> str:
        """
        Save the inflation of a month of the base currency CSV, a percentage (2.9 is 2.90%, the
        `%` optional): an empty one, or ESTIMATED, is yet to be known (see
        Currency._load_inflation). It replaces the one of that month, keeping every other
        byte of the file, else it is a new row: only the month before the first one or after
        the last one, as they are consecutive. What follows from it (the CPI, the estimated
        services) changes with it. Returns the month.
        """
        inflation = self.load().base_currency.monthly_inflation
        path = self.settings.base_currency_path
        month = parse_month(month, "month")
        text = str(value).strip().removesuffix("%").strip()
        if not text or text.lower() == ESTIMATED:
            cell = ESTIMATED
        else:
            number = _parse_number(text, f"inflation of {month}")
            if number <= -100:
                raise ValueError("The inflation must be above -100%")
            cell = f"{value_text(number)}%"

        months = [str(m) for m in inflation.index]  # in the order of the rows
        if months and month not in months:
            before, after = str(inflation.index[0] - 1), str(inflation.index[-1] + 1)
            if month not in (before, after):
                raise ValueError(
                    f"The months of the inflation must be consecutive: the next one to add is {after}, "
                    f"or {before} before the first one, not {month}"
                )

        csv_file = self._read_file(len(months), path)
        lines, new_row = csv_file.lines, {"month": month, INFLATION_COLUMN: cell}
        if month in months:
            line = csv_file.row_lines[months.index(month)]
            lines[line] = self._replaced_line(lines[0], lines[line], new_row)
        else:
            header = next(csv.reader([lines[0]], delimiter=";"))
            buf = io.StringIO()
            csv.writer(buf, delimiter=";", lineterminator="").writerow([new_row.get(c, "") for c in header])
            first = not months or Period(month, freq="M") < inflation.index[0]
            lines.insert(1 if first else csv_file.row_lines[-1] + 1, buf.getvalue())
        # The data must still load (an estimate needs a known inflation before it): else it is undone
        with self._all_or_nothing(path):
            self._write_file(csv_file)
            try:
                self._load()
            except LedgerDataError as e:
                raise ValueError(str(e).removeprefix("ValueError: ")) from None
        return month
