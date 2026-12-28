# MIT License
#
# Copyright (c) [2024] [Ashwin Natarajan]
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

from lib.f1_types import (F1PacketBase, F1PacketType, PacketCarDamageData,
                          PacketCarSetupData, PacketCarStatusData,
                          PacketCarTelemetry2Data, PacketCarTelemetryData,
                          PacketEventData, PacketFinalClassificationData,
                          PacketHeader, PacketLapData, PacketLapPositionsData,
                          PacketLobbyInfoData, PacketMotionData,
                          PacketMotionExData, PacketParticipantsData,
                          PacketSessionData, PacketSessionHistoryData,
                          PacketTimeTrialData, PacketTyreSetsData)
import allure
import pytest

from lib.f1_types import (ActualTyreCompound, LapData, Nationality, Platform,
                          ResultStatus, SessionType23, SessionType24,
                          VisualTyreCompound)
from lib.f1_types.base_pkt import (F1BaseEnum, F1CompareableEnum,
                                   F1RawValueEnum, F1SubPacketBase)
from .tests_parser_base import F1TypesTest

pytestmark = [allure.epic("f1_types"), allure.feature("Base types")]


# --- Helper classes for testing ---

class Color(F1BaseEnum):
    RED = 1
    GREEN = 2
    BLUE = 3

class Severity(F1CompareableEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3

class Shape(F1RawValueEnum):
    """Stand-in for any enum whose source keeps inventing values we don't declare."""
    CIRCLE = 1
    SQUARE = 2
    UNKNOWN = 255

    def __str__(self):
        # Dict lookup keyed by member: exercises hashing/equality of the pseudo-members
        return {
            Shape.CIRCLE: "Circle",
            Shape.SQUARE: "Square",
            Shape.UNKNOWN: "Unknown",
        }[self]

    def has_corners(self):
        # Membership check that deliberately lumps unknowns in with one known value
        return self in [Shape.SQUARE, Shape.UNKNOWN]

class Code(F1RawValueEnum):
    """Stand-in for a str-valued enum whose source keeps inventing codes we don't declare."""
    SMALL = "SMAL"
    LARGE = "LARG"
    UNKNOWN = "????"

class Grade(F1RawValueEnum):
    """Stand-in for an enum migrated with the UNDECLARED sentinel, next to a game-declared UNKNOWN."""
    UNDECLARED = -1
    LOW = 1
    HIGH = 2
    UNKNOWN = 255

MIGRATED_ENUMS = [ResultStatus, LapData.PitStatus, ActualTyreCompound, VisualTyreCompound, SessionType23,
                  SessionType24, Nationality, Platform]

class PacketWithoutToJSON(F1PacketBase):
    ABSTRACT = True

    def __init__(self, header):
        super().__init__(header)

class SubPacketWithoutToJSON(F1SubPacketBase):
    def __init__(self, _data: int):
        pass

class DummyDiffPacket(F1SubPacketBase):
    __slots__ = ("a", "b")

    def __init__(self, a, b):
        self.a = a
        self.b = b

    def toJSON(self):
        return {"a": self.a, "b": self.b}

class OtherPacket(F1SubPacketBase):
    __slots__ = ("x",)

    def __init__(self, x):
        self.x = x

    def toJSON(self):
        return {"x": self.x}

# --- Test cases ---

@allure.story("Base enum")
class TestF1BaseEnum(F1TypesTest):
    def test_from_value_valid(self):
        self.assertEqual(Color(1), Color.RED)
        self.assertEqual(Color(3), Color.BLUE)

    def test_from_value_invalid(self):
        self.assertFalse(Color.isValid(99))

@allure.story("Comparable enum")
class TestF1CompareableEnum(F1TypesTest):
    def test_comparison(self):
        self.assertTrue(Severity.LOW < Severity.MEDIUM)
        self.assertTrue(Severity.HIGH > Severity.MEDIUM)
        self.assertTrue(Severity.LOW <= Severity.LOW)
        self.assertTrue(Severity.HIGH >= Severity.HIGH)
        self.assertFalse(Severity.MEDIUM == Severity.HIGH)
        self.assertTrue(Severity.MEDIUM != Severity.HIGH)

    def test_invalid_comparison(self):
        with self.assertRaises(TypeError):
            _ = Severity.LOW < "not-an-enum"

@allure.story("Packet base")
class TestF1PacketBase(F1TypesTest):
    def setUp(self):
        self.m_header = self.getRandomHeader(packet_type=F1PacketType.MOTION, game_year=25, num_players=22)

    def test_header_assignment(self):
        packet = PacketWithoutToJSON(self.m_header)
        self.assertEqual(packet.m_header, self.m_header)

    def test_not_implemented(self):
        packet = PacketWithoutToJSON(self.m_header)
        with self.assertRaises(NotImplementedError):
            packet.toJSON()

@allure.story("Sub-packet base")
class TestF1SubPacketBase(F1TypesTest):
    def test_not_implemented(self):
        packet = SubPacketWithoutToJSON(1)
        with self.assertRaises(NotImplementedError):
            packet.toJSON()

    def test_diff_no_changes(self):
        p1 = DummyDiffPacket(1, 2)
        p2 = DummyDiffPacket(1, 2)
        changes = p1.diff_fields(p2)
        self.assertEqual(changes, {})

    def test_diff_with_changes(self):
        p1 = DummyDiffPacket(1, 2)
        p2 = DummyDiffPacket(1, 3)
        changes = p1.diff_fields(p2)
        self.assertEqual(changes, {"b": {"old_value": 2, "new_value": 3}})

    def test_diff_with_field_subset(self):
        p1 = DummyDiffPacket(1, 2)
        p2 = DummyDiffPacket(9, 3)
        changes = p1.diff_fields(p2, ["b"])
        self.assertEqual(changes, {"b": {"old_value": 2, "new_value": 3}})

    def test_diff_type_mismatch(self):
        p1 = DummyDiffPacket(1, 2)
        p2 = OtherPacket(5)
        with self.assertRaises(TypeError):
            p1.diff_fields(p2)

    def test_hashable(self):
        # Since overriding __eq__ disables the builtin __hash__ method,
        # this tc ensures that the explict __hash__ definition works and doesn't break
        mapping = {
            Severity.LOW: "low",
            Severity.MEDIUM: "medium",
            Severity.HIGH: "high",
        }

        self.assertEqual(mapping[Severity.LOW], "low")
        self.assertEqual(mapping[Severity.MEDIUM], "medium")
        self.assertEqual(mapping[Severity.HIGH], "high")

@allure.story("Raw value enum")
class TestF1RawValueEnum:
    """Undeclared values must be indistinguishable from UNKNOWN, while still
    carrying the incoming raw value."""

    # --- sanity: declared members are untouched ---

    @pytest.mark.parametrize("value, expected", [(1, Shape.CIRCLE), (2, Shape.SQUARE),
                                                 (255, Shape.UNKNOWN)])
    def test_declared_values_still_resolve(self, value, expected):
        assert Shape(value) is expected

    def test_declared_member_is_not_unknown(self):
        assert not Shape.CIRCLE.is_unknown()
        assert Shape.CIRCLE.raw_value == 1

    def test_sentinel_itself_is_not_flagged_unknown(self):
        # UNKNOWN is a declared member, so it reports its own value and no raw payload
        assert not Shape.UNKNOWN.is_unknown()
        assert Shape.UNKNOWN.raw_value == 255

    def test_pseudo_members_are_not_enumerated(self):
        Shape(50)
        assert list(Shape) == [Shape.CIRCLE, Shape.SQUARE, Shape.UNKNOWN]

    def test_non_int_still_raises(self):
        with pytest.raises(ValueError):
            Shape("nope")

    def test_bool_is_not_captured_as_a_raw_value(self):
        # True collides with CIRCLE's value and is resolved by the stdlib before
        # _missing_ runs; False reaches _missing_ and is rejected rather than
        # being recorded as a raw value
        assert Shape(True) is Shape.CIRCLE
        with pytest.raises(ValueError):
            Shape(False)

    # --- equality: no functional change from plain safeCast-to-UNKNOWN ---

    def test_two_different_unknowns_are_equal(self):
        assert Shape(50) == Shape(60)

    @pytest.mark.parametrize("value", [4, 50, 60, 254])
    def test_unknown_equals_the_sentinel(self, value):
        assert Shape(value) == Shape.UNKNOWN

    def test_unknown_not_equal_to_declared_member(self):
        assert Shape(50) != Shape.CIRCLE

    def test_unknowns_hash_like_the_sentinel(self):
        assert hash(Shape(50)) == hash(Shape(60)) == hash(Shape.UNKNOWN)

    def test_unknowns_collapse_in_a_set(self):
        assert {Shape(50), Shape(60), Shape.UNKNOWN} == {Shape.UNKNOWN}

    def test_unknown_works_as_a_dict_key(self):
        # __str__ does a dict lookup keyed by member, so this must resolve
        assert {Shape.UNKNOWN: "unknown"}[Shape(50)] == "unknown"

    def test_unknown_matches_in_membership_checks(self):
        # Guards the `self in [...]` pattern used to group unknowns with a known value
        assert Shape(50).has_corners()

    def test_str_matches_the_sentinel(self):
        assert str(Shape(50)) == str(Shape.UNKNOWN) == "Unknown"

    def test_value_matches_the_sentinel(self):
        assert Shape(50).value == Shape.UNKNOWN.value

    def test_comparison_with_foreign_type(self):
        assert Shape(50) != "not-an-enum"
        assert Shape.CIRCLE != 1

    # --- the payload: the whole point of the exercise ---

    @pytest.mark.parametrize("value", [4, 50, 60, 254])
    def test_raw_value_is_preserved(self, value):
        assert Shape(value).raw_value == value

    def test_unknowns_are_flagged(self):
        assert Shape(50).is_unknown()

    def test_equal_unknowns_keep_distinct_raw_values(self):
        x, y = Shape(50), Shape(60)
        assert x == y
        assert x.raw_value != y.raw_value

    def test_pseudo_members_do_not_grow_the_member_table(self):
        # Pseudo-members are not interned, so the table stays exactly as declared no
        # matter what arrives on the wire
        before = len(Shape._value2member_map_)
        for value in range(3, 250):
            Shape(value)
        assert len(Shape._value2member_map_) == before

    def test_equal_unknowns_need_not_be_identical(self):
        # The cost of not interning is identity, which the class contract already excludes
        assert Shape(50) is not Shape(50)
        assert Shape(50) == Shape(50)
        assert Shape(50).raw_value == Shape(50).raw_value

    def test_safe_cast_preserves_raw_value(self):
        # safeCast is the path callers actually use
        assert Shape.safeCast(50, Shape.UNKNOWN).raw_value == 50

@allure.story("safeCastMultiple")
@allure.title("safeCastMultiple matches safeCast per value: {enum_name}, {values}")
@pytest.mark.parametrize("enum_name, values", [
    ("Shape", [1, 2, 255, 1]),
    ("Shape", [1, 50, 2, 60]),
    ("Severity", [1, 99, 2]),
    ("Shape", []),
])
def test_safe_cast_multiple_matches_safe_cast(enum_name: str, values: list) -> None:
    """Lists of declared values, of declared and undeclared ones, and an empty one, on an enum that keeps raw values
    (Shape) and one that doesn't (Severity).

    Expected: the same members, raw values and plain ints as calling safeCast() on each value, in order."""
    enum_cls = {"Shape": Shape, "Severity": Severity}[enum_name]
    expected = [enum_cls.safeCast(value) for value in values]

    cast = enum_cls.safeCastMultiple(values)

    assert cast == expected
    assert [type(value) for value in cast] == [type(value) for value in expected]
    assert [getattr(value, "raw_value", value) for value in cast] == \
        [getattr(value, "raw_value", value) for value in expected]


@allure.story("Raw value enum: str values")
class TestF1RawValueEnumStrValued:
    """The same contract on a str-valued enum, where the sentinel's type is str."""

    def test_declared_values_still_resolve(self):
        assert Code("SMAL") is Code.SMALL

    def test_unknown_code_resolves_to_the_sentinel(self):
        assert Code("ZZZZ") == Code.UNKNOWN
        assert Code("ZZZZ").is_unknown()

    def test_raw_value_is_preserved(self):
        assert Code("ZZZZ").raw_value == "ZZZZ"

    def test_two_different_unknowns_are_equal_but_keep_raw_values(self):
        x, y = Code("AAAA"), Code("BBBB")
        assert x == y
        assert x.raw_value != y.raw_value

    def test_unknowns_hash_like_the_sentinel(self):
        assert hash(Code("AAAA")) == hash(Code.UNKNOWN)

    def test_pseudo_members_are_not_enumerated(self):
        Code("ZZZZ")
        assert list(Code) == [Code.SMALL, Code.LARGE, Code.UNKNOWN]

    def test_int_still_raises_on_a_str_valued_enum(self):
        # Mirror image of test_non_int_still_raises: a value of the wrong type is a type
        # error, not an undeclared wire value
        with pytest.raises(ValueError):
            Code(1)

    def test_unknown_str_values_are_not_interned(self):
        # Unlike a fixed-width int field, the space of incoming strings is unbounded, so
        # caching pseudo-members would let a corrupt stream grow the enum without limit
        before = len(Code._value2member_map_)
        for i in range(1000):
            Code(f"{i:04d}")
        assert len(Code._value2member_map_) == before

    def test_uninterned_unknowns_are_still_equal_and_usable_as_keys(self):
        # The cost of not interning is identity, which the class contract already excludes
        assert Code("ZZZZ") is not Code("ZZZZ")
        assert Code("ZZZZ") == Code("ZZZZ")
        assert {Code.UNKNOWN: "unknown"}[Code("ZZZZ")] == "unknown"


@allure.story("Raw value enum: isValid")
class TestF1RawValueEnumIsValid:
    """isValid must keep meaning 'is a declared member' after an enum migrates onto
    F1RawValueEnum, since call sites guard on it."""

    @pytest.mark.parametrize("value", [1, 2, 255])
    def test_declared_values_are_valid(self, value):
        assert Shape.isValid(value)

    @pytest.mark.parametrize("value", [3, 50, 254])
    def test_undeclared_values_are_not_valid(self, value):
        # Would be True if isValid still just asked "does the cast succeed?"
        assert not Shape.isValid(value)

    def test_wrong_type_is_not_valid(self):
        assert not Shape.isValid("nope")

    def test_declared_str_values_are_valid(self):
        assert Code.isValid("SMAL")
        assert not Code.isValid("ZZZZ")

    def test_members_themselves_are_valid(self):
        # Call sites pass members as well as raw values
        assert Shape.isValid(Shape.CIRCLE)


@allure.story("Raw value enum: UNDECLARED sentinel")
class TestF1RawValueEnumUndeclaredSentinel:
    """An enum declaring UNDECLARED takes it as the sentinel, leaving the game's own UNKNOWN a plain wire value.
    One without it keeps UNKNOWN as the sentinel."""

    def test_undeclared_value_aliases_undeclared_not_unknown(self):
        assert Grade(50) == Grade.UNDECLARED
        assert Grade(50) != Grade.UNKNOWN
        assert Grade(50).raw_value == 50
        assert Grade(50).is_unknown()

    def test_game_unknown_is_still_its_declared_member(self):
        assert Grade(255) is Grade.UNKNOWN
        assert not Grade(255).is_unknown()

    def test_undeclared_str_is_the_sentinel_name(self):
        assert str(Grade(50)) == "UNDECLARED"

    def test_safe_cast_keeps_the_raw_value(self):
        assert Grade.safeCast(50).raw_value == 50

    def test_without_undeclared_the_sentinel_is_unknown(self):
        assert Shape(50) == Shape.UNKNOWN

    def test_declared_members_leave_out_undeclared(self):
        assert Grade.declared_members() == [Grade.LOW, Grade.HIGH, Grade.UNKNOWN]

    def test_declared_members_of_an_enum_without_undeclared_is_every_member(self):
        assert Shape.declared_members() == list(Shape)

    def test_undeclared_is_not_valid(self):
        # UNDECLARED is ours, not a value the game declares
        assert not Grade.isValid(-1)
        assert not Grade.isValid(Grade.UNDECLARED)

    def test_game_unknown_stays_valid(self):
        assert Grade.isValid(255)


@allure.story("Raw value enum: migrated enums")
@pytest.mark.parametrize("enum_cls", MIGRATED_ENUMS, ids=lambda cls: cls.__qualname__)
class TestMigratedRawValueEnums:
    """Enums moved onto F1RawValueEnum with UNDECLARED: an undeclared wire value is a member, not a bare int."""

    def test_undeclared_value_is_a_member_keeping_its_raw_value(self, enum_cls):
        member = enum_cls.safeCast(200)
        assert member == enum_cls.UNDECLARED
        assert member.raw_value == 200

    def test_declared_members_leave_out_undeclared(self, enum_cls):
        assert enum_cls.UNDECLARED not in enum_cls.declared_members()
        assert len(enum_cls.declared_members()) == len(enum_cls) - 1

    def test_undeclared_is_not_valid(self, enum_cls):
        assert not enum_cls.isValid(enum_cls.UNDECLARED)
        assert all(enum_cls.isValid(member) for member in enum_cls.declared_members())


@allure.story("Raw value enum: migrated enums")
@pytest.mark.parametrize("enum_cls", [ActualTyreCompound, VisualTyreCompound], ids=lambda cls: cls.__qualname__)
def test_undeclared_tyre_compound_still_prints_unknown(enum_cls):
    """HUD tyre icons are keyed by the compound's str, and had an 'Unknown' entry before the migration."""
    assert str(enum_cls.safeCast(200)) == "Unknown"

@allure.story("Raw value enum: migrated enums")
@allure.title("Undeclared {enum_cls.__name__} prints Unknown and keeps its byte")
@pytest.mark.parametrize("enum_cls", [Nationality, Platform], ids=lambda cls: cls.__qualname__)
def test_undeclared_participant_enum_prints_unknown(enum_cls):
    """An undeclared wire byte reads as 'Unknown' in JSON, and raw_value still gives the byte to re-pack."""
    member = enum_cls.safeCast(200)
    assert str(member) == "Unknown"
    assert member.raw_value == 200

@allure.story("Slots")
def test_subpacket_instances_are_fully_slotted():
    class TestSubPacket(F1SubPacketBase):
        __slots__ = ("value",)

        def __init__(self):
            self.value = 42

        def toJSON(self):
            return {"value": self.value}

    packet = TestSubPacket()

    assert not hasattr(packet, "__dict__")

    with pytest.raises(AttributeError):
        packet.undeclared_attribute = 123

@allure.story("Slots")
def test_packet_instances_are_fully_slotted():
    class TestPacket(F1PacketBase):
        ABSTRACT = True
        __slots__ = ()

        def __init__(self, header):
            super().__init__(header)

        def toJSON(self, include_header=False):
            return {}

    packet = TestPacket(None)

    assert not hasattr(packet, "__dict__")

    with pytest.raises(AttributeError):
        packet.undeclared_attribute = 123

# --- PACKET_ID registration ---

def _all_parsers():
    return {packet_type: F1PacketBase.parser_for(packet_type) for packet_type in F1PacketType}

@allure.story("Packet registry")
def test_every_packet_type_has_a_parser():
    assert [t for t, cls in _all_parsers().items() if cls is None] == []

@allure.story("Packet registry")
def test_parsers_match_the_packet_classes():
    assert _all_parsers() == {
        F1PacketType.MOTION: PacketMotionData,
        F1PacketType.SESSION: PacketSessionData,
        F1PacketType.LAP_DATA: PacketLapData,
        F1PacketType.EVENT: PacketEventData,
        F1PacketType.PARTICIPANTS: PacketParticipantsData,
        F1PacketType.CAR_SETUPS: PacketCarSetupData,
        F1PacketType.CAR_TELEMETRY: PacketCarTelemetryData,
        F1PacketType.CAR_STATUS: PacketCarStatusData,
        F1PacketType.FINAL_CLASSIFICATION: PacketFinalClassificationData,
        F1PacketType.LOBBY_INFO: PacketLobbyInfoData,
        F1PacketType.CAR_DAMAGE: PacketCarDamageData,
        F1PacketType.SESSION_HISTORY: PacketSessionHistoryData,
        F1PacketType.TYRE_SETS: PacketTyreSetsData,
        F1PacketType.MOTION_EX: PacketMotionExData,
        F1PacketType.TIME_TRIAL: PacketTimeTrialData,
        F1PacketType.LAP_POSITIONS: PacketLapPositionsData,
        F1PacketType.CAR_TELEMETRY_2: PacketCarTelemetry2Data,
    }

@allure.story("Packet registry")
def test_missing_packet_id_is_rejected():
    with pytest.raises(TypeError, match="NoId must define: PACKET_ID"):
        class NoId(F1PacketBase):    # pylint: disable=unused-variable
            pass

@allure.story("Packet registry")
def test_non_enum_packet_id_is_rejected():
    with pytest.raises(TypeError, match="RawId must define: PACKET_ID"):
        class RawId(F1PacketBase):    # pylint: disable=unused-variable
            PACKET_ID = 2

@allure.story("Packet registry")
def test_duplicate_packet_id_is_rejected_and_keeps_the_original():
    before = _all_parsers()
    with pytest.raises(TypeError, match="SecondLapData claims LAP_DATA, already parsed by PacketLapData"):
        class SecondLapData(F1PacketBase):    # pylint: disable=unused-variable
            PACKET_ID = F1PacketType.LAP_DATA

    assert _all_parsers() == before

@allure.story("Packet registry")
def test_abstract_class_registers_nothing():
    before = _all_parsers()

    class Abstract(F1PacketBase):    # pylint: disable=unused-variable
        ABSTRACT = True

    assert _all_parsers() == before

@allure.story("Packet registry")
def test_abstract_is_not_inherited():
    class Abstract(F1PacketBase):
        ABSTRACT = True

    with pytest.raises(TypeError, match="Concrete must define: PACKET_ID"):
        class Concrete(Abstract):    # pylint: disable=unused-variable
            pass

@allure.story("Packet registry")
def test_packet_id_is_not_inherited():
    with pytest.raises(TypeError, match="LapDataSubclass must define: PACKET_ID"):
        class LapDataSubclass(PacketLapData):    # pylint: disable=unused-variable
            pass

