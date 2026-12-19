from __future__ import annotations

import os
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# pylint: disable=wrong-import-position
import pytest  # noqa: E402
from PIL import Image  # noqa: E402
from psd_tools import PSDImage  # noqa: E402
from psd_tools.api.layers import PixelLayer  # noqa: E402
from psd_tools.constants import Tag  # noqa: E402
from psd_tools.psd import engine_data  # noqa: E402
from psd_tools.psd.descriptor import DescriptorBlock, RawData, String  # noqa: E402
from psd_tools.psd.tagged_blocks import (  # noqa: E402
    TaggedBlock,
    TaggedBlocks,
    TypeToolObjectSetting,
)
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    """Provide a shared offscreen `QApplication` instance for GUI and QPainter tests."""
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


def _excel_col_letter(col_idx_zero: int) -> str:
    letters = ""
    num = col_idx_zero + 1
    while num > 0:
        num, rem = divmod(num - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def write_xlsx_workbook(
    target_path: Path, sheets: dict[str, list[dict[str, Any]]]
) -> Path:
    """Write a minimal valid OpenXML `.xlsx` file readable by `fastexcel` and `polars`."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_names = list(sheets.keys())

    content_overrides = "\n".join(
        f'  <Override PartName="/xl/worksheets/sheet{idx}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.worksheet+xml"/>'
        for idx in range(1, len(sheet_names) + 1)
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="xml" ContentType="application/xml"/>\n'
        '  <Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet.main+xml"/>\n'
        f"{content_overrides}\n"
        "</Types>\n"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" '
        'Target="xl/workbook.xml"/>\n'
        "</Relationships>\n"
    )

    wb_sheets = "\n".join(
        f'    <sheet name="{escape(name)}" sheetId="{idx}" r:id="rId{idx}"/>'
        for idx, name in enumerate(sheet_names, start=1)
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\n'
        f"  <sheets>\n{wb_sheets}\n  </sheets>\n"
        "</workbook>\n"
    )

    wb_rels = "\n".join(
        f'  <Relationship Id="rId{idx}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{idx}.xml"/>'
        for idx in range(1, len(sheet_names) + 1)
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        f"{wb_rels}\n"
        "</Relationships>\n"
    )

    with zipfile.ZipFile(target_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types_xml)
        archive.writestr("_rels/.rels", root_rels_xml)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)

        for s_idx, name in enumerate(sheet_names, start=1):
            rows = sheets[name]
            headers = list(rows[0].keys()) if rows else []
            xml_rows: list[str] = []

            if headers:
                header_cells = "".join(
                    f'<c r="{_excel_col_letter(c_idx)}1" t="inlineStr">'
                    f'<is><t xml:space="preserve">{escape(str(col))}</t></is></c>'
                    for c_idx, col in enumerate(headers)
                )
                xml_rows.append(f'    <row r="1">{header_cells}</row>')

            for r_offset, row_dict in enumerate(rows, start=2):
                cells: list[str] = []
                for c_idx, col in enumerate(headers):
                    val = row_dict.get(col, "")
                    cell_ref = f"{_excel_col_letter(c_idx)}{r_offset}"
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        cells.append(f'<c r="{cell_ref}"><v>{val}</v></c>')
                    else:
                        cells.append(
                            f'<c r="{cell_ref}" t="inlineStr">'
                            f'<is><t xml:space="preserve">{escape(str(val))}</t></is></c>'
                        )
                xml_rows.append(f'    <row r="{r_offset}">{"".join(cells)}</row>')

            sheet_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\n'
                f"  <sheetData>\n{chr(10).join(xml_rows)}\n  </sheetData>\n"
                "</worksheet>\n"
            )
            archive.writestr(f"xl/worksheets/sheet{s_idx}.xml", sheet_xml)

    return target_path


def build_sample_psd(
    target_path: Path,
    initial_text: str = "Placeholder",
    justification: int = 0,
) -> Path:
    """Create a synthetic PSD containing `Background`, `Avatar`, and `FullName` TypeLayer."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    psd = PSDImage.new("RGBA", (360, 260), color=(245, 247, 250, 255))

    PixelLayer.frompil(
        Image.new("RGBA", (360, 260), (245, 247, 250, 255)),
        psd,
        name="Background",
        top=0,
        left=0,
    )
    PixelLayer.frompil(
        Image.new("RGBA", (100, 100), (200, 60, 60, 255)),
        psd,
        name="Avatar",
        top=20,
        left=20,
    )
    text_layer = PixelLayer.frompil(
        Image.new("RGBA", (220, 48), (20, 20, 20, 255)),
        psd,
        name="FullName",
        top=150,
        left=40,
    )
    if text_layer._record.tagged_blocks is None:  # pylint: disable=protected-access
        text_layer._record.tagged_blocks = (
            TaggedBlocks()
        )  # pylint: disable=protected-access

    ps_editor_text = f"{initial_text}\r"
    eng_obj = engine_data.EngineData()
    editor = engine_data.Dict()
    editor["Text"] = engine_data.String(ps_editor_text)

    fill = engine_data.Dict()
    fill["Type"] = engine_data.Integer(1)
    fill["Values"] = engine_data.List(
        [
            engine_data.Float(1.0),
            engine_data.Float(0.1),
            engine_data.Float(0.2),
            engine_data.Float(0.75),
        ]
    )
    ss_data = engine_data.Dict()
    ss_data["Font"] = engine_data.Integer(0)
    ss_data["FontSize"] = engine_data.Float(26.0)
    ss_data["FillColor"] = fill
    ss = engine_data.Dict()
    ss["StyleSheetData"] = ss_data
    s_run = engine_data.Dict()
    s_run["StyleSheet"] = ss
    style_run = engine_data.Dict()
    style_run["RunArray"] = engine_data.List([s_run])
    style_run["RunLengthArray"] = engine_data.List(
        [engine_data.Integer(len(ps_editor_text))]
    )

    p_props = engine_data.Dict()
    p_props["Justification"] = engine_data.Integer(justification)
    p_sheet = engine_data.Dict()
    p_sheet["Properties"] = p_props
    p_run = engine_data.Dict()
    p_run["ParagraphSheet"] = p_sheet
    para_run = engine_data.Dict()
    para_run["RunArray"] = engine_data.List([p_run])
    para_run["RunLengthArray"] = engine_data.List(
        [engine_data.Integer(len(ps_editor_text))]
    )

    eng_dict = engine_data.Dict()
    eng_dict["Editor"] = editor
    eng_dict["StyleRun"] = style_run
    eng_dict["ParagraphRun"] = para_run

    f0 = engine_data.Dict()
    f0["Name"] = engine_data.String("DejaVuSans")
    res_dict = engine_data.Dict()
    res_dict["FontSet"] = engine_data.List([f0])

    eng_obj["EngineDict"] = eng_dict
    eng_obj["ResourceDict"] = res_dict

    td = DescriptorBlock(classID=b"TxLr")
    td[b"Txt "] = String(value=initial_text)
    td[b"EngineData"] = RawData(value=eng_obj)
    tysh = TypeToolObjectSetting(
        version=1,
        transform=(1.0, 0.0, 0.0, 1.0, 40.0, 150.0),
        text_version=50,
        text_data=td,
        warp_version=1,
        warp=DescriptorBlock(classID=b"warp"),
        left=40,
        top=150,
        right=260,
        bottom=198,
    )
    text_layer._record.tagged_blocks[Tag.TYPE_TOOL_OBJECT_SETTING] = (
        TaggedBlock(  # pylint: disable=protected-access
            key=Tag.TYPE_TOOL_OBJECT_SETTING, data=tysh
        )
    )
    psd._update_record()  # pylint: disable=protected-access
    psd.save(str(target_path))
    return target_path
