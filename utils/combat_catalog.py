"""Embedded and user-defined catalogs for melee, armor, techniques, and styles."""

from __future__ import annotations

import json
import math
from dataclasses import is_dataclass, replace
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Callable, Dict, Generic, Iterable, List, Mapping, Optional, TypeVar, get_args, get_origin, get_type_hints

from calculators.injury import ArmorRecord
from calculators.melee_combat import MeleeWeaponRecord, StyleRecord, TechniqueRecord
from utils.local_json import quarantine_json, write_atomic_json
from utils.weapon_catalog import application_data_dir


MELEE_CATALOG_SCHEMA = "gurps-calculadora.melee-catalog.v1"
ARMOR_CATALOG_SCHEMA = "gurps-calculadora.armor-catalog.v1"
TECHNIQUE_CATALOG_SCHEMA = "gurps-calculadora.technique-catalog.v1"
STYLE_CATALOG_SCHEMA = "gurps-calculadora.style-catalog.v1"

T = TypeVar("T")


@lru_cache(maxsize=None)
def _record_fields(kind):
    return tuple(get_type_hints(kind).items())


def _typed(value, kind):
    """Check normalized custom records before search or a widget consumes them."""
    if kind is Any:
        return True
    if kind is float:
        return type(value) in (int, float) and math.isfinite(value)
    origin = get_origin(kind)
    if origin is list:
        item_type, = get_args(kind)
        return isinstance(value, list) and all(_typed(item, item_type) for item in value)
    if origin is dict:
        key_type, item_type = get_args(kind)
        return isinstance(value, dict) and all(_typed(k, key_type) and _typed(v, item_type)
                                               for k, v in value.items())
    return type(value) is kind and (not is_dataclass(kind) or all(
        _typed(getattr(value, field), typ) for field, typ in _record_fields(kind)))


def _custom_identifier(name: str, kind: str) -> str:
    safe = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or kind
    return f"custom.{kind}.{safe}"


class _Catalog(Generic[T]):
    def __init__(self, schema: str, key: str, factory: Callable[[Mapping[str, Any]], T],
                 builtin_path: Path, user_path: Path, load_user: bool = True):
        self.schema = schema
        self.key = key
        self.factory = factory
        self.builtin_path = builtin_path
        self.user_path = user_path
        self.builtin = self._records(self._read_document(builtin_path), embedded=True)
        self.custom: List[T] = []
        self.load_warning: Optional[Path] = None
        self._writes_blocked = False
        if load_user:
            try:
                self.custom = self._records(self._read_document(user_path))
            except FileNotFoundError:
                pass  # A fresh profile does not yet have a custom catalog.
            except OSError:
                self.load_warning = user_path
                self._writes_blocked = True
            except ValueError:
                try:
                    self.load_warning = quarantine_json(user_path)
                except OSError:
                    self.load_warning = user_path
                    self._writes_blocked = True

    def _read_document(self, path: Path) -> Dict[str, Any]:
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
        except (ValueError, RecursionError) as exc:
            raise ValueError("invalid_catalog_json") from exc
        if not isinstance(document, dict) or document.get("schema") != self.schema:
            raise ValueError("invalid_catalog_schema")
        if not isinstance(document.get(self.key), list):
            raise ValueError("invalid_catalog_records")
        return document

    def _records(self, document: Mapping[str, Any], *, embedded=False) -> List[T]:
        records = []
        identifiers = []
        for value in document[self.key]:
            if not isinstance(value, Mapping):
                raise ValueError("invalid_catalog_record")
            try:
                record = self.factory(value)
                if not embedded and not _typed(record, type(record)):
                    raise ValueError("invalid_catalog_record")
                if isinstance(record, MeleeWeaponRecord) and not record.damage_modes:
                    raise ValueError("incomplete_catalog_record")
            except (TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
                raise ValueError("invalid_catalog_record") from exc
            identifier = getattr(record, "identifier", "")
            name = getattr(record, "name", "")
            if not identifier or not name:
                raise ValueError("incomplete_catalog_record")
            identifiers.append(identifier)
            records.append(record)
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("duplicate_catalog_identifier")
        return records

    @property
    def records(self) -> List[T]:
        return self.builtin + self.custom

    def get(self, identifier: str) -> Optional[T]:
        for record in reversed(self.records):
            if getattr(record, "identifier") == identifier:
                return record
        return None

    def _document(self, records: Iterable[T]) -> Dict[str, Any]:
        return {self.schema_key: self.schema, self.key: [record.to_dict() for record in records]}

    @property
    def schema_key(self) -> str:
        return "schema"

    def save_custom(self, record: T, kind: str) -> None:
        if not getattr(record, "identifier").startswith("custom."):
            record = replace(record, identifier=_custom_identifier(getattr(record, "name"), kind))
        existing = {getattr(item, "identifier"): item for item in self.custom}
        existing[getattr(record, "identifier")] = record
        self._commit(existing.values())

    def import_file(self, path: Path) -> int:
        imported = self._records(self._read_document(Path(path)))
        existing = {getattr(item, "identifier"): item for item in self.custom}
        for item in imported:
            identifier = getattr(item, "identifier")
            if not identifier.startswith("custom."):
                identifier = "custom.imported." + identifier
                setattr(item, "identifier", identifier)
            existing[identifier] = item
        self._commit(existing.values())
        return len(imported)

    def _commit(self, records: Iterable[T]) -> None:
        if self._writes_blocked:
            raise PermissionError(str(self.user_path))
        candidate = sorted(records, key=lambda item: getattr(item, "identifier"))
        document = self._document(candidate)
        self._records(document)
        write_atomic_json(self.user_path, document)
        self.custom = candidate

    def export_file(self, path: Path, records: Optional[Iterable[T]] = None) -> None:
        path = Path(path)
        if self.load_warning is not None and path.resolve() == self.load_warning.resolve():
            raise PermissionError(str(path))
        write_atomic_json(path, self._document(list(records) if records is not None else self.custom))


def _source_priority(source: str) -> int:
    return 9 if source == "Basic Set" else 0


class MeleeWeaponCatalog(_Catalog[MeleeWeaponRecord]):
    def __init__(self, catalog_path: Optional[Path] = None, user_path: Optional[Path] = None,
                 load_user: bool = True):
        root = Path(__file__).resolve().parents[1]
        super().__init__(
            MELEE_CATALOG_SCHEMA, "weapons", MeleeWeaponRecord.from_dict,
            Path(catalog_path) if catalog_path else root / "data" / "melee_weapons.json",
            Path(user_path) if user_path else application_data_dir() / "melee_weapons.json",
            load_user,
        )

    @property
    def weapons(self) -> List[MeleeWeaponRecord]:
        return self.records

    def search(self, query: str = "", tech_level: Optional[str] = None,
               source: Optional[str] = None, category: Optional[str] = None,
               skill: Optional[str] = None) -> List[MeleeWeaponRecord]:
        needle = query.casefold().strip()
        results = []
        for record in self.records:
            if needle and needle not in " ".join([record.name] + record.aliases).casefold():
                continue
            if tech_level is not None and record.tech_level.casefold() != str(tech_level).casefold():
                continue
            if source is not None and source.casefold() not in record.source.casefold():
                continue
            if category is not None and category.casefold() not in record.category.casefold():
                continue
            if skill is not None and not any(skill.casefold() in value.casefold() for value in record.skills):
                continue
            results.append(record)
        return sorted(results, key=lambda item: (item.name.casefold(), _source_priority(item.source), item.identifier))

    def save_custom(self, record: MeleeWeaponRecord) -> None:
        if not record.damage_modes:
            raise ValueError("incomplete_catalog_record")
        super().save_custom(record, "melee-weapon")


class ArmorCatalog(_Catalog[ArmorRecord]):
    def __init__(self, catalog_path: Optional[Path] = None, user_path: Optional[Path] = None,
                 load_user: bool = True):
        root = Path(__file__).resolve().parents[1]
        super().__init__(
            ARMOR_CATALOG_SCHEMA, "armor", ArmorRecord.from_dict,
            Path(catalog_path) if catalog_path else root / "data" / "armor.json",
            Path(user_path) if user_path else application_data_dir() / "armor.json",
            load_user,
        )

    @property
    def armor(self) -> List[ArmorRecord]:
        return self.records

    def search(self, query: str = "", tech_level: Optional[str] = None,
               source: Optional[str] = None, location: Optional[str] = None,
               armor_type: Optional[str] = None) -> List[ArmorRecord]:
        needle = query.casefold().strip()
        results = []
        for record in self.records:
            if needle and needle not in record.name.casefold():
                continue
            if tech_level is not None and record.tech_level.casefold() != str(tech_level).casefold():
                continue
            if source is not None and source.casefold() not in record.source.casefold():
                continue
            if location is not None and "all" not in record.locations and location not in record.locations:
                continue
            if armor_type == "flexible" and not record.flexible:
                continue
            if armor_type == "rigid" and not record.rigid:
                continue
            if armor_type == "ablative" and not (record.ablative or record.semi_ablative):
                continue
            results.append(record)
        return sorted(results, key=lambda item: (item.name.casefold(), _source_priority(item.source), item.identifier))

    def save_custom(self, record: ArmorRecord) -> None:
        super().save_custom(record, "armor")


class TechniqueCatalog(_Catalog[TechniqueRecord]):
    def __init__(self, catalog_path: Optional[Path] = None, user_path: Optional[Path] = None,
                 load_user: bool = True):
        root = Path(__file__).resolve().parents[1]
        super().__init__(
            TECHNIQUE_CATALOG_SCHEMA, "techniques", TechniqueRecord.from_dict,
            Path(catalog_path) if catalog_path else root / "data" / "techniques.json",
            Path(user_path) if user_path else application_data_dir() / "techniques.json",
            load_user,
        )

    @property
    def techniques(self) -> List[TechniqueRecord]:
        return self.records

    def search(self, query: str = "", prerequisite: Optional[str] = None,
               profile: Optional[str] = None, style: Optional[str] = None,
               include_silly: bool = False) -> List[TechniqueRecord]:
        needle = query.casefold().strip()
        results = []
        for record in self.records:
            if needle and needle not in record.name.casefold():
                continue
            if prerequisite is not None and not any(
                prerequisite.casefold() in item.casefold() for item in record.prerequisites
            ):
                continue
            if profile == "realistic" and record.profile == "cinematic":
                continue
            if profile == "basic" and record.source != "Basic Set":
                continue
            if record.silly and not include_silly:
                continue
            if style is not None and style not in record.style_ids:
                continue
            results.append(record)
        return sorted(results, key=lambda item: (item.name.casefold(), item.page, item.identifier))

    def save_custom(self, record: TechniqueRecord) -> None:
        super().save_custom(record, "technique")


class StyleCatalog(_Catalog[StyleRecord]):
    def __init__(self, catalog_path: Optional[Path] = None, user_path: Optional[Path] = None,
                 load_user: bool = True):
        root = Path(__file__).resolve().parents[1]
        super().__init__(
            STYLE_CATALOG_SCHEMA, "styles", StyleRecord.from_dict,
            Path(catalog_path) if catalog_path else root / "data" / "styles.json",
            Path(user_path) if user_path else application_data_dir() / "styles.json",
            load_user,
        )

    @property
    def styles(self) -> List[StyleRecord]:
        return self.records

    def search(self, query: str = "", source: Optional[str] = None,
               skill: Optional[str] = None, technique: Optional[str] = None,
               profile: Optional[str] = None) -> List[StyleRecord]:
        needle = query.casefold().strip()
        results = []
        for record in self.records:
            if needle and needle not in record.name.casefold():
                continue
            if source is not None and source.casefold() not in record.source.casefold():
                continue
            if skill is not None and not any(skill.casefold() in item.casefold() for item in record.required_skills):
                continue
            if technique is not None and not any(
                technique.casefold() in item.casefold()
                for item in record.techniques + record.cinematic_techniques
            ):
                continue
            if profile == "realistic" and record.profile == "cinematic":
                continue
            if profile == "basic" and record.source != "Basic Set":
                continue
            results.append(record)
        return sorted(results, key=lambda item: (item.name.casefold(), item.page, item.identifier))

    def save_custom(self, record: StyleRecord) -> None:
        super().save_custom(record, "style")
