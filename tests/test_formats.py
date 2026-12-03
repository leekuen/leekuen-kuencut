"""兩份共用格式：範例檔讀進來再存回去一字不差，壞資料會被擋下並講清楚哪裡錯。"""

import copy
import json

import pytest

from kuencut import jsonfile
from kuencut.formats import SAMPLES_DIR, edit_list, script_sheet

SHEET_SAMPLE = SAMPLES_DIR / "script_sheet.json"
EDIT_SAMPLE = SAMPLES_DIR / "edit_list.json"


@pytest.mark.parametrize("module,sample", [(script_sheet, SHEET_SAMPLE), (edit_list, EDIT_SAMPLE)])
def test_sample_round_trip_is_byte_identical(tmp_path, module, sample):
    obj = module.load(sample)
    out = tmp_path / sample.name
    module.save(obj, out)
    assert out.read_bytes() == sample.read_bytes()
    # 再來一輪也一樣
    module.save(module.load(out), out)
    assert out.read_bytes() == sample.read_bytes()


def test_sample_files_are_canonical_utf8_lf():
    for sample in (SHEET_SAMPLE, EDIT_SAMPLE):
        raw = sample.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw
        assert raw.endswith(b"}\n")
        assert "\\u" not in raw.decode("utf-8")  # 中文原樣存，不跳脫


def test_bom_file_is_still_readable(tmp_path):
    p = tmp_path / "bom.json"
    p.write_bytes(b"\xef\xbb\xbf" + SHEET_SAMPLE.read_bytes())
    assert script_sheet.load(p).title == script_sheet.load(SHEET_SAMPLE).title


def test_script_sheet_fields():
    sheet = script_sheet.load(SHEET_SAMPLE)
    assert [r.row for r in sheet.rows] == list(range(1, len(sheet.rows) + 1))
    assert {r.shot_type for r in sheet.rows} <= set(script_sheet.SHOT_TYPES)
    assert sheet.total_seconds() == pytest.approx(15.0)


def test_edit_list_fields_and_script_link():
    el = edit_list.load(EDIT_SAMPLE)
    sheet = script_sheet.load(SHEET_SAMPLE)
    assert el.fps == 30
    assert edit_list.missing_script_rows(el, sheet) == []
    c1 = el.clips[0]
    assert (c1.length, c1.timeline_out) == (90, 90)
    assert el.frames_to_seconds(c1.subtitles[1].start) == pytest.approx(1.5)
    assert el.seconds_to_frames(1.5) == 45


def test_ntsc_frame_rate_conversion():
    el = edit_list.EditList(fps_num=30000, fps_den=1001, width=1080, height=1920)
    assert el.seconds_to_frames(el.frames_to_seconds(1799)) == 1799


def test_missing_script_rows_reported():
    el = edit_list.load(EDIT_SAMPLE)
    sheet = script_sheet.load(SHEET_SAMPLE)
    sheet.rows = sheet.rows[:3]
    assert edit_list.missing_script_rows(el, sheet) == [4, 5]


def _sheet_data():
    return json.loads(SHEET_SAMPLE.read_text(encoding="utf-8"))


def _edit_data():
    return json.loads(EDIT_SAMPLE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "mutate,expect",
    [
        (lambda d: d.update(format="other"), "不是"),
        (lambda d: d.update(version=2), "第 2 版"),
        (lambda d: d["rows"][0].pop("line"), "少了欄位"),
        (lambda d: d["rows"][0].update(extra=1), "不認得"),
        (lambda d: d["rows"][1].update(row=5), "連號"),
        (lambda d: d["rows"][0].update(shot_type="drone"), "畫面類型"),
        (lambda d: d["rows"][0].update(est_seconds=-1), "不能小於"),
        (lambda d: d["rows"][0].update(est_seconds="3"), "應該是數字"),
        (lambda d: d["rows"][0].update(row=True), "應該是整數"),
    ],
)
def test_script_sheet_rejects_bad_data(mutate, expect):
    data = _sheet_data()
    mutate(data)
    with pytest.raises(jsonfile.FormatError, match=expect):
        script_sheet.from_dict(data)


@pytest.mark.parametrize(
    "mutate,expect",
    [
        (lambda d: d["clips"][1].update(id="c1"), "重複"),
        (lambda d: d["clips"][0].update(track="music"), "軌道"),
        (lambda d: d["clips"][0].update(source_out=48), "終點要大於起點"),
        (lambda d: d["clips"][0].update(source="C:/x.mp4"), "相對路徑"),
        (lambda d: d["clips"][0].update(source="../x.mp4"), "相對路徑"),
        (lambda d: d["clips"][0].update(source="footage\\A001.mp4"), "相對路徑"),
        (lambda d: d["clips"][0].update(script_row=0), "不能小於"),
        (lambda d: d["clips"][0]["subtitles"][0].update(end=0), "晚於開始"),
        (lambda d: d["clips"][0]["subtitles"][1].update(end=200), "超出"),
        (lambda d: d.update(fps_den=0), "不能小於"),
    ],
)
def test_edit_list_rejects_bad_data(mutate, expect):
    data = _edit_data()
    mutate(data)
    with pytest.raises(jsonfile.FormatError, match=expect):
        edit_list.from_dict(data)


def test_null_script_row_allowed(tmp_path):
    data = _edit_data()
    data["clips"][1]["script_row"] = None
    out = tmp_path / "e.json"
    edit_list.save(edit_list.from_dict(copy.deepcopy(data)), out)
    assert json.loads(out.read_text(encoding="utf-8")) == data


def test_save_refuses_invalid_object(tmp_path):
    sheet = script_sheet.load(SHEET_SAMPLE)
    sheet.rows[0].shot_type = "drone"
    out = tmp_path / "s.json"
    with pytest.raises(jsonfile.FormatError):
        script_sheet.save(sheet, out)
    assert not out.exists()


def test_corrupt_file_gives_plain_error(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{ not json", encoding="utf-8")
    with pytest.raises(jsonfile.FormatError, match="壞掉"):
        script_sheet.load(p)
