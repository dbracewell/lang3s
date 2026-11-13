from lang3s.training.event.build_frames import EventFrame


def test_event_frame_initialization_and_to_dict():
    frame = EventFrame(
        event_type="event:process:change:killing",
        patient_preps={"of", "by"},
        complement_preps={"with", "in"},
    )
    assert frame.event_type == "event:process:change:killing"
    d = frame.to_dict()
    assert d["event_type"] == "event:process:change:killing"
    assert d["patient_preps"] == ["by", "of"]
    assert d["complement_preps"] == ["in", "with"]


def test_event_frame_defaults():
    frame = EventFrame(event_type="event:process:motion")
    assert frame.patient_preps == {"of"}
    assert frame.complement_preps == set()
    d = frame.to_dict()
    assert d["patient_preps"] == ["of"]
    assert d["complement_preps"] == []
