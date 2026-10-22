"""The cruise directory: configuration, parameters, and plan versions.

Layout::

    cruise-dir/
      cruise.toml      CruiseConfig
      params.toml      Params as first written; every plan version snapshots its own
      plan/vNNNN.json  immutable plan versions
      plan/current     name of the current version
      layers/ track/ assets/ basemap/ cache/
"""

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from modcruise.bathymetry import Bathymetry, fill_depths
from modcruise.feed import iso_z
from modcruise.models import (
    CruiseConfig,
    Params,
    Plan,
    PlanMeta,
    load_config,
    load_params,
)
from modcruise.schedule import Schedule, compute_schedule
from modcruise.zones import Violation, check_zones

SUBDIRS = ("plan", "layers", "track", "assets", "basemap", "cache")


class StaleVersionError(Exception):
    """The plan being saved was loaded from a version that is no longer current."""


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


_UMASK = _umask()
"""Read once at import, while the process is single-threaded. ``os.umask`` is process-global,
so reading it later would zero it for an instant while other threads create files."""


def _write_text_atomic(path: Path, text: str) -> None:
    """Write ``text`` to a uniquely named ``.part`` file beside ``path`` and rename it into place.

    A crash mid-write leaves at most a ``.part`` file, never a truncated ``path``.
    Two writers of one target never share the temp name. The file gets the
    usual umask-based mode, not the 0600 of a temp file.
    """
    f = tempfile.NamedTemporaryFile(
        "w", dir=path.parent, prefix=path.name + ".", suffix=".part", delete=False
    )
    part = Path(f.name)
    try:
        with f:
            f.write(text)
        os.chmod(part, 0o666 & ~_UMASK)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    if isinstance(v, datetime):
        return iso_z(v)
    if isinstance(v, str):
        escaped = (
            v.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'
    if isinstance(v, Path):
        return _toml_value(str(v))
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")


def _toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else _toml_value(k)


def _table_lines(table: dict, path: str | None = None) -> list[str]:
    """The lines of one table: its scalars, then each dict value as a ``[path.key]`` sub-table."""
    lines = [
        f"{_toml_key(k)} = {_toml_value(v)}"
        for k, v in table.items()
        if v is not None and not isinstance(v, dict)
    ]
    for k, v in table.items():
        if isinstance(v, dict):
            sub = f"{path}.{_toml_key(k)}" if path else _toml_key(k)
            lines += ["", f"[{sub}]", *_table_lines(v, sub)]
    return lines


def _write_toml(data: dict, path: Path) -> None:
    """Write a dict as TOML: scalars, then ``[table]`` sections, then ``[[array]]`` tables.

    ``None`` values and empty lists are skipped, so a hand-written ``[[array]]``
    table can follow. Lists of scalars become inline arrays. Lists of dicts become
    arrays of tables. A dict inside a table becomes a ``[parent.child]`` table, to any depth.
    """
    lines: list[str] = []
    tables: list[tuple[str, dict]] = []
    arrays: list[tuple[str, list[dict]]] = []
    for k, v in data.items():
        if v is None or v == []:
            continue
        if isinstance(v, dict):
            tables.append((k, v))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            arrays.append((k, v))
        else:
            lines.append(f"{k} = {_toml_value(v)}")
    for name, table in tables:
        lines += ["", f"[{_toml_key(name)}]", *_table_lines(table, _toml_key(name))]
    for name, rows in arrays:
        for row in rows:
            lines += ["", f"[[{name}]]", *_table_lines(row)]
    _write_text_atomic(path, "\n".join(lines) + "\n")


class Cruise:
    """A cruise directory with versioned plans.

    Examples
    --------
    >>> c = Cruise.open(Path("DY999/"))  # doctest: +SKIP
    >>> s = c.schedule()  # doctest: +SKIP
    >>> c.save(plan, author="gv", message="moved S03")  # doctest: +SKIP
    """

    def __init__(self, path: Path, config: CruiseConfig, params: Params) -> None:
        self.path = Path(path)
        self.config = config
        #: Parameters as written to ``params.toml`` at init. Every plan version carries its own
        #: snapshot in ``Plan.params``, and the schedule uses that snapshot, so editing
        #: ``params.toml`` after init changes nothing until a plan is saved with new params.
        self.params = params
        self._bathy: Bathymetry | None = None

    @property
    def layers_dir(self) -> Path:
        """The layers folder from ``[layers] dir``, resolved against the cruise directory."""
        d = self.config.layers.dir
        return d if d.is_absolute() else self.path / d

    @property
    def cache_dir(self) -> Path:
        """Server-side caches, such as rendered grid tiles."""
        return self.path / "cache"

    @property
    def bathymetry(self) -> Bathymetry:
        """The grids of ``cruise.toml``, opened on first use.

        Raises
        ------
        FileNotFoundError
            Naming the first grid file that is missing.
        """
        if self._bathy is None:
            for p in self.config.grid_paths(self.path):
                if not p.exists():
                    raise FileNotFoundError(f"bathymetry grid not found: {p}")
            self._bathy = Bathymetry.from_specs(self.config.bathymetry, self.path)
        return self._bathy

    @classmethod
    def init(cls, path: Path, config: CruiseConfig, params: Params | None = None) -> "Cruise":
        """Create the directory layout, write config and params, save an empty plan as v1."""
        path = Path(path)
        if (path / "cruise.toml").exists():
            raise FileExistsError(f"{path / 'cruise.toml'} exists; refusing to overwrite a cruise")
        params = Params() if params is None else params
        for d in SUBDIRS:
            (path / d).mkdir(parents=True, exist_ok=True)
        _write_toml(config.model_dump(by_alias=True), path / "cruise.toml")
        _write_toml(params.model_dump(), path / "params.toml")
        c = cls(path, config, params)
        c.save(Plan(params=params), author="init", message="empty plan")
        return c

    @classmethod
    def open(cls, path: Path) -> "Cruise":
        """Open an existing cruise directory."""
        path = Path(path)
        cfg = path / "cruise.toml"
        if not cfg.exists():
            raise FileNotFoundError(f"{cfg} not found")
        return cls(path, load_config(cfg), load_params(path / "params.toml"))

    # versions -------------------------------------------------------------

    @property
    def _plan_dir(self) -> Path:
        return self.path / "plan"

    def _version_path(self, version: int) -> Path:
        return self._plan_dir / f"v{version:04d}.json"

    def _current_version(self) -> int | None:
        f = self._plan_dir / "current"
        if not f.exists():
            return None
        text = f.read_text().strip()
        if not text:
            raise ValueError("plan/current is empty")
        return int(text[1:])

    def versions(self) -> list[PlanMeta]:
        """Metadata of every saved version, ascending.

        Only the ``meta`` block is validated, so a version saved under older, looser
        rules (a zero speed, say) still appears in the history.
        """
        out = []
        for p in sorted(self._plan_dir.glob("v*.json")):
            meta = json.loads(p.read_text()).get("meta")
            if meta is not None:
                out.append(PlanMeta.model_validate(meta))
        return out

    def load(self, version: int) -> Plan:
        """Load one version."""
        return Plan.from_json(self._version_path(version).read_text())

    @property
    def plan(self) -> Plan:
        """The current version."""
        cur = self._current_version()
        if cur is None:
            raise FileNotFoundError(f"{self._plan_dir / 'current'} not found")
        return self.load(cur)

    def save(self, plan: Plan, author: str, message: str, force: bool = False) -> Plan:
        """Write the plan as a new version and make it current.

        Raises
        ------
        StaleVersionError
            If ``plan.meta.version`` is not the current version and ``force`` is false.
        pydantic.ValidationError
            If the plan fails validation, for example duplicate item ids.
        """
        cur = self._current_version()
        if plan.meta is not None and cur is not None and plan.meta.version != cur and not force:
            raise StaleVersionError(
                f"plan is from version {plan.meta.version}, current is {cur}; "
                "reload or save with force=True"
            )
        n = 1 if cur is None else cur + 1
        meta = PlanMeta(version=n, author=author, saved_at=datetime.now(UTC), message=message)
        # model_copy skips validators; re-validate so a bad plan never reaches disk
        saved = Plan.model_validate(plan.model_dump() | {"meta": meta.model_dump()})
        _write_text_atomic(self._version_path(n), saved.to_json())
        _write_text_atomic(self._plan_dir / "current", f"v{n:04d}\n")
        return saved

    def restore(self, version: int, author: str, message: str) -> Plan:
        """Save an old version as a new one, keeping the current actual times and anchor.

        The anchor is dropped when the restored version has no item with its id.
        """
        old = self.load(version)
        current = self.plan
        actuals = {it.id: it.actual for it in current.items}
        items = [
            it.model_copy(update={"actual": actuals[it.id]}) if it.id in actuals else it
            for it in old.items
        ]
        anchor = current.anchor
        if anchor is not None and anchor.item_id not in {it.id for it in items}:
            anchor = None
        restored = old.model_copy(update={"items": items, "meta": current.meta, "anchor": anchor})
        return self.save(restored, author=author, message=message)

    # computations ---------------------------------------------------------

    def schedule(self, plan: Plan | None = None) -> Schedule:
        """Schedule the current (or given) plan with the cruise's allowed end."""
        plan = self.plan if plan is None else plan
        return compute_schedule(plan, allowed_end=self.config.allowed_end)

    def check(self, plan: Plan | None = None) -> list[Violation]:
        """Zone violations of the current (or given) plan."""
        return check_zones(self.plan if plan is None else plan)

    def fill_depths(self, bathy: Bathymetry, plan: Plan | None = None) -> Plan:
        """Fill grid depths into the current (or given) plan. Does not save."""
        return fill_depths(self.plan if plan is None else plan, bathy)
