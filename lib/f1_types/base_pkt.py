# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from abc import abstractmethod
from enum import Enum
from functools import total_ordering
from typing import (Any, ClassVar, Dict, List, Optional, Sequence, Tuple, Type,
                    TypeVar, Union, overload)

from .errors import PacketCountValidationError, PacketParsingError
from .header import F1PacketType, PacketHeader

# -------------------------------------- TYPES -------------------------------------------------------------------------

T_Enum = TypeVar("T_Enum", bound="F1BaseEnum")
T_SubPacket = TypeVar("T_SubPacket", bound="F1SubPacketBase")

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class F1BaseEnum(Enum):
    @classmethod
    def isValid(cls, value: int) -> bool:
        """
        Check if the given value is a valid enum value.

        Args:
            value (int): The value to validate.

        Returns:
            bool: True if valid for this enum.
        """
        try:
            cls(value)
            return True
        except (ValueError, TypeError):
            return False

    @overload
    @classmethod
    def safeCast(
        cls: Type[T_Enum],
        _value: Union[int, T_Enum],
    ) -> Union[T_Enum, int]:
        ...

    @overload
    @classmethod
    def safeCast(
        cls: Type[T_Enum],
        _value: Union[int, T_Enum],
        _default: T_Enum,
    ) -> T_Enum:
        ...

    @classmethod
    def safeCast(
        cls: Type[T_Enum],
        value: Union[int, T_Enum],
        default: Optional[T_Enum] = None,
    ) -> Union[T_Enum, int]:
        """
        Safely cast a value to the enum type.

        Args:
            value (int): The value to cast.
            default (Optional[T_Enum]): The default value to return if casting fails.

        Returns:
            Optional[F1BaseEnum]: The cast enum value.
        """
        # cls(value) does this same lookup first, behind a much slower call path
        try:
            return cls._value2member_map_[value]
        except (KeyError, TypeError):
            pass
        try:
            return cls(value)
        except ValueError:
            return default if default is not None else value

    @classmethod
    def safeCastMultiple(cls: Type[T_Enum], values: Sequence[Union[int, T_Enum]]) -> List[Union[T_Enum, int]]:
        """
        safeCast() each value. Faster than calling safeCast() in a loop.

        Args:
            values (Sequence[int]): The values to cast.

        Returns:
            List[Union[F1BaseEnum, int]]: What safeCast() returns for each value, in order.
        """
        members = cls._value2member_map_
        try:
            return [members[value] for value in values]
        except (KeyError, TypeError):
            return [cls.safeCast(value) for value in values]

    def __str__(self):
        """Return the string representation of this object

        Returns:
            str: string representation
        """

        return self.name

@total_ordering
class F1CompareableEnum(F1BaseEnum):
    """
    Base class for Enums that require comparison support.

    Inherits from F1BaseEnum and adds ordering operators
    based on the underlying integer values.

    Note:
        Only use this class for Enums where ordering of values makes sense.
    """

    __hash__ = F1BaseEnum.__hash__

    def __eq__(self, other: Any) -> bool:
        """
        Check equality with another enum of the same type.

        Args:
            other (Any): The object to compare.

        Returns:
            bool: True if values are equal.
        """
        if isinstance(other, self.__class__):
            return self.value == other.value
        return NotImplemented

    def __lt__(self, other: Any) -> bool:
        """
        Check if this enum's value is less than another's.

        Args:
            other (Any): The object to compare.

        Returns:
            bool: True if this value is less than the other.
        """
        if isinstance(other, self.__class__):
            return self.value < other.value
        return NotImplemented

class F1RawValueEnum(F1BaseEnum):
    """
    Base class for Enums whose wire values the game keeps extending without telling us.

    A value that isn't a declared member yields a pseudo-member that is
    indistinguishable from the enum's sentinel - same value, equal to it, same hash,
    same str() - while additionally remembering the value that actually came off the
    wire, via `raw_value`.

    The sentinel is `UNDECLARED = -1`, kept apart from any UNKNOWN or INVALID the game
    itself sends. Enums migrated before it existed use their `UNKNOWN` member instead,
    until they move to `UNDECLARED`.

    All unknown values compare equal to each other and to the sentinel, while no longer
    discarding the incoming value.

    Works for both int-valued enums (most wire fields) and str-valued ones (e.g. the
    four-character event codes in packet 3).

    Migrating an enum onto this class is a base-class change plus an `UNDECLARED = -1`
    member; declared members behave exactly as they did before, so migrated and unmigrated
    enums can be mixed freely. Iterate `declared_members()` rather than the enum to leave
    the sentinel out.

    Note:
        Derived Enums must declare UNDECLARED (or, for older ones, UNKNOWN).
        Compare with the sentinel using `==`, never `is`: two unknowns are equal but
        are not the same object. `is` is safe for the other declared members.
    """

    def __init__(self, *_args: Any) -> None:
        """Cache the hash: set and dict lookups hash members several times per car per frame."""
        self._cached_hash: int = hash((self.__class__, self._value_))

    @classmethod
    def _sentinel(cls) -> "F1RawValueEnum":
        """The member an undeclared value aliases: UNDECLARED, else the older UNKNOWN."""
        sentinel = cls.__members__.get("UNDECLARED")
        return cls.UNKNOWN if sentinel is None else sentinel

    @classmethod
    def declared_members(cls) -> List["F1RawValueEnum"]:
        """Every member except the UNDECLARED sentinel, e.g. to list or draw real values."""
        return [member for member in cls if member.name != "UNDECLARED"]

    @classmethod
    def _missing_(cls, value: Any) -> Optional["F1RawValueEnum"]:
        """
        Build a pseudo-member for an undeclared wire value.

        Args:
            value (Any): The unrecognised value.

        Returns:
            Optional[F1RawValueEnum]: A pseudo-member aliasing the sentinel, or None if the
                value is not of the sentinel's own type (letting the Enum machinery raise
                as usual).
        """
        sentinel = cls._sentinel()
        # Only a value of the sentinel's own type can be a wire value this enum simply
        # hasn't declared yet. On an int-valued enum a str is a type error, not a new
        # value, and must still raise
        if isinstance(value, bool) or not isinstance(value, type(sentinel._value_)):
            return None

        # Deliberately not added to the enum's member table, so the table stays exactly
        # as declared no matter what arrives on the wire
        pseudo = object.__new__(cls)
        # Indistinguishable from the sentinel...
        pseudo._value_ = sentinel._value_
        pseudo._name_ = sentinel._name_
        # ...except that it remembers what came off the wire
        pseudo._raw_value_ = value
        # object.__new__() skips __init__()
        pseudo._cached_hash = hash(sentinel)
        return pseudo

    @classmethod
    def isValid(cls, value: Any) -> bool:
        """
        Check whether the given value is one this enum actually declares.

        Overridden because the inherited implementation asks "does cls(value) succeed?",
        which is always True here - undeclared values resolve to a pseudo-member instead
        of raising. Keeping the original meaning matters for migration: call sites that
        guard on isValid() behave the same before and after an enum moves onto this class.

        Args:
            value (Any): The value to validate.

        Returns:
            bool: True if the value maps to a declared member other than the UNDECLARED sentinel.
        """
        try:
            member = cls(value)
        except (ValueError, TypeError):
            return False
        # UNDECLARED is ours, not a value the game declares, so it has no wire byte either
        return not member.is_unknown() and member.name != "UNDECLARED"

    @property
    def raw_value(self) -> Any:
        """The value as it came off the wire. Same as .value for declared members."""
        return getattr(self, "_raw_value_", self._value_)

    def is_unknown(self) -> bool:
        """Whether this member came from a value the enum doesn't declare."""
        return getattr(self, "_raw_value_", None) is not None

    def __eq__(self, other: Any) -> bool:
        """
        Check equality with another member of the same enum.

        Args:
            other (Any): The object to compare.

        Returns:
            bool: True if both refer to the same enum value. All unknowns are equal.
        """
        if isinstance(other, self.__class__):
            return self._value_ == other._value_
        return NotImplemented

    def __hash__(self) -> int:
        """Hash by enum value, so unknowns key identically to UNKNOWN."""
        return self._cached_hash

class F1PacketBase:
    """
    Base class for parsed F1 telemetry packets.
    All derived classes must use __slots__, and set PACKET_ID to the packet type they parse.
    A class that parses no packet type (a test double) sets ABSTRACT = True instead.
    """

    __slots__ = ("m_header",)

    # Annotated only: concrete subclasses always set it, so readers never see None
    PACKET_ID: ClassVar[F1PacketType]
    _PARSERS: ClassVar[Dict[F1PacketType, Type["F1PacketBase"]]] = {}

    def __init_subclass__(cls, **kwargs) -> None:
        """Fail at import time if a subclass did not say which packet type it parses, or claims a taken one"""

        super().__init_subclass__(**kwargs)
        # __dict__ holds only this class's own body, so a parent's ABSTRACT or PACKET_ID is not inherited
        if cls.__dict__.get("ABSTRACT", False):
            return
        packet_id = cls.__dict__.get("PACKET_ID")
        if not isinstance(packet_id, F1PacketType):
            raise TypeError(f"{cls.__name__} must define: PACKET_ID")
        if (taken_by := F1PacketBase._PARSERS.get(packet_id)) is not None:
            raise TypeError(f"{cls.__name__} claims {packet_id.name}, already parsed by {taken_by.__name__}")
        F1PacketBase._PARSERS[packet_id] = cls

    @staticmethod
    def parser_for(packet_id: F1PacketType) -> Optional[Type["F1PacketBase"]]:
        """The class that parses packet_id, or None if no class claims it."""
        return F1PacketBase._PARSERS.get(packet_id)

    def __init__(self, header: PacketHeader) -> None:
        """
        Initializes the PacketHeaderParser with the raw packet data.

        Args:
            data (bytes): Raw binary data representing the packet header.
        """

        self.m_header: PacketHeader = header

    @abstractmethod
    def toJSON(self, include_header: Optional[bool] = False) -> Dict[str, Any]:
        """Converts the object to a dictionary suitable for JSON serialization.

        Arguments:
            include_header(bool): Whether header should be included in the dict. Default: False

        Returns:
            Dict[str, Any]: A dictionary representing the JSON-compatible data.
        """
        raise NotImplementedError(f"{self.__class__.__name__} must implement toJSON()")

class F1SubPacketBase:
    """
    Base class for parsed nested F1 telemetry packets.
    All derived classes must use __slots__.
    """

    # F1PacketBase can guarantee that m_header is present,
    # F1SubPacketBase cannot make any such guarantees. Hence the empty __slots__ tuple
    __slots__ = ()

    @abstractmethod
    def toJSON(self) -> Dict[str, Any]:
        raise NotImplementedError(f"{self.__class__.__name__} must implement toJSON()")

    def diff_fields(
        self: T_SubPacket,
        other: T_SubPacket,
        fields: Optional[List[str]] = None
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compare two packet objects and return a dict of changed fields.

        Args:
            other: Another object of the same subclass.
            fields: Optional list of field names to check.
                    If None, defaults to this class's __slots__.

        Returns:
            Dict[str, Dict[str, Any]]: {field: {"old_value": old, "new_value": new}}
        """
        if type(self) is not type(other):
            raise TypeError(
                f"Cannot diff objects of different types: {type(self)} vs {type(other)}"
            )

        if fields is None:
            fields = self.__slots__

        changes: Dict[str, Dict[str, Any]] = {}
        for field in fields:
            old_val = getattr(self, field)
            new_val = getattr(other, field)
            if old_val != new_val:
                changes[field] = {"old_value": old_val, "new_value": new_val}

        return changes

    @classmethod
    def parse_array(
        cls: type[T_SubPacket],
        data: bytes,
        offset: int,
        item_len: int,
        count: int,
        max_count: int,
        **item_kwargs: Any
    ) -> Tuple[List[T_SubPacket], int]:
        """
        Parse a fixed number of sub-packets of this subclass from the data.

        Args:
            data (bytes): The raw data buffer.
            offset (int): The starting offset in the data.
            item_len (int): The length in bytes of each item.
            count (int): The number of items to parse.
            max_count (int): The maximum allowed items.
            **item_kwargs: Extra args passed to the subclass constructor.

        Returns:
            tuple[list[T_SubPacket], int]: A list of parsed sub-packets and the updated offset.
        """

        total_raw_len = max_count * item_len
        raw = data[offset : offset + total_raw_len]
        expected_len = count * item_len

        if count > max_count:
            raise PacketCountValidationError(
                f"Too many {cls.__name__} items: {count} > {max_count}"
            )
        if total_raw_len < expected_len:
            raise PacketParsingError(
                f"Insufficient {cls.__name__} data: "
                f"expected {expected_len} bytes, got {total_raw_len} for {count} items"
            )

        items = [
            cls(raw[i : i + item_len], **item_kwargs)
            for i in range(0, expected_len, item_len)
        ]
        return items, offset + total_raw_len
