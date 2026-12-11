"""Face-following crop: tracking one person, the camera path and its FFmpeg script."""

import pytest

from creatoros.render import faces, graph
from creatoros.render.faces import Face, Sample
from creatoros.render.settings import RenderSettings


def s(*xs: float, cut: bool = False, size: float = 0.1) -> Sample:
    return Sample([Face(x, 0.4, size, 0.9) for x in xs], cut)


def test_track_keeps_one_person_and_starts_again_at_a_cut() -> None:
    samples = [
        s(0.3, 0.7),  # two people of the same size: the first is taken
        s(0.32, 0.7),
        s(0.7),  # only the other person: not followed (too far), counted as lost
        s(0.34, 0.68),
        s(0.8, cut=True),  # new shot: follow whoever is there
        s(0.78),
    ]
    assert faces.track(samples) == [0.3, 0.32, None, 0.34, 0.8, 0.78]
    big_second = [Sample([Face(0.2, 0.4, 0.05, 0.9), Face(0.6, 0.4, 0.2, 0.9)], False)]
    assert faces.track(big_second) == [0.6]


def test_gaps_are_interpolated_and_long_ones_return_to_the_centre() -> None:
    assert faces.fill([None, 0.2, None, 0.4, None]) == pytest.approx([0.2, 0.2, 0.3, 0.4, 0.4])
    assert faces.fill([None, None]) == [0.5, 0.5]
    gaps = faces.centre_long_gaps([0.2, None, 0.3, None, None, None, 0.6], longest=2)
    assert gaps == [0.2, None, 0.3, 0.5, 0.5, 0.5, 0.6]


def test_path_ignores_small_moves_does_not_lag_and_pans_slowly() -> None:
    assert faces.dead_zone([0.5, 0.52, 0.48, 0.6, 0.61], 0.05) == pytest.approx(
        [0.5, 0.5, 0.5, 0.55, 0.56]
    )
    step = [0.2] * 30 + [0.8] * 30
    smooth = faces.smooth(step, 6, 0.5)
    # forwards-backwards: symmetric around the step, so the move is centred on it
    assert smooth[29] == pytest.approx(1 - smooth[30], abs=1e-6)
    assert faces.limit_speed([0.0, 1.0, 1.0, 1.0], 0.3) == pytest.approx([0, 0.3, 0.6, 0.9])
    assert faces.shots([False, False, True, True, False, True]) == [(0, 2), (2, 5), (5, 6)]


def test_camera_path_jumps_at_cuts_and_stays_in_the_frame() -> None:
    n = 6 * 4  # 4 s of samples
    centres: list[float | None] = [0.2] * 12 + [0.95] * 12
    cuts = [False] * 12 + [True] + [False] * 11
    p = faces.camera_path(centres, cuts, source=(1920, 1080), duration=4, out_fps=30)
    assert p.crop_width == 606 and p.crop_height == 1076 and p.cuts == 1 and not p.fallback
    assert len(p.xs) == 120 and all(0 <= x <= 1920 - 606 for x in p.xs)
    assert p.xs[0] == round(0.2 * 1920 - 303)  # face centred in the crop
    assert p.xs[-1] == 1920 - 606  # 0.95 is past the edge: clamped
    jumps = [abs(b - a) for a, b in zip(p.xs, p.xs[1:], strict=False)]
    assert max(jumps) > 900 and sorted(jumps)[-2] == 0  # one jump at the cut, still otherwise
    assert n == len(centres)
    none = faces.camera_path([None] * 24, [False] * 24, source=(1920, 1080), duration=4,
                             out_fps=30)  # fmt: skip
    assert none.fallback and set(none.xs) == {(1920 - 606) // 2}
    script = faces.sendcmd(p, 30)
    assert script.startswith(f"0.0000 crop x {p.xs[0]};") and script.count("\n") == 2


def test_face_layout_filter_graph() -> None:
    crop = graph.FaceCrop("/x/cam.cmd", 606, 1076, 81)
    g = graph.filter_graph(RenderSettings(template="face"), None, 0, crop)
    assert g.startswith("[0:v]sendcmd=f='/x/cam.cmd',crop=w=606:h=1076:x=81:y=(ih-1076)/2,")
    with pytest.raises(AssertionError):
        graph.filter_graph(RenderSettings(template="face"), None, 0)
