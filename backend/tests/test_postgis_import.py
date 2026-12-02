"""导入器纯逻辑测试：不连接数据库，不依赖个人归档。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.postgis_import import (  # noqa: E402
    SEMICIRCLES_PER_DEGREE,
    Counters,
    _number,
    _position,
    build_point_rows,
)


class PostgisImportTests(unittest.TestCase):
    def test_number_rejects_unknown_and_bool(self) -> None:
        self.assertEqual(_number(12.5), 12.5)
        self.assertIsNone(_number("unknown"))
        self.assertIsNone(_number(True))
        self.assertIsNone(_number(None))

    def test_position_converts_semicircles_and_rejects_out_of_range(self) -> None:
        counters = Counters()
        lon_sc = 113.1 * SEMICIRCLES_PER_DEGREE
        lat_sc = 23.1 * SEMICIRCLES_PER_DEGREE
        lon, lat = _position({"position_long": lon_sc, "position_lat": lat_sc}, {}, counters)
        self.assertAlmostEqual(lon, 113.1, places=4)
        self.assertAlmostEqual(lat, 23.1, places=4)
        self.assertEqual(_position({}, {}, counters), (None, None))
        self.assertEqual(
            _position({"position_long": 999 * SEMICIRCLES_PER_DEGREE,
                       "position_lat": 23.1 * SEMICIRCLES_PER_DEGREE}, {}, counters),
            (None, None),
        )
        self.assertEqual(counters.rejected["out_of_range_coordinate"], 1)

    def test_record_mapping_keeps_no_gps_row_and_null_metrics(self) -> None:
        counters = Counters()
        messages = [
            {"message_type": "record", "fields": {"timestamp": "2024-02-16T09:36:53", "distance": 0.0},
             "field_metadata": {"timestamp": {"type": "date_time"}}},
            {"message_type": "record", "fields": {
                "timestamp": "2024-02-16T09:37:03", "distance": 5.0, "heart_rate": 140,
                "position_long": 113.1 * SEMICIRCLES_PER_DEGREE,
                "position_lat": 23.1 * SEMICIRCLES_PER_DEGREE,
            }, "field_metadata": {"timestamp": {"type": "date_time"}}},
        ]
        rows = list(build_point_rows(messages, counters))
        self.assertEqual([row[0] for row in rows], [1, 2])
        self.assertIsNone(rows[0][2])  # lon
        self.assertIsNone(rows[0][5])  # heart_rate
        self.assertIsNotNone(rows[1][2])  # lon
        self.assertEqual(counters.points_seen, 2)
        self.assertEqual(counters.null_metrics["heart_rate_bpm"], 1)
        self.assertEqual(counters.null_metrics["distance_m"], 0)
        self.assertTrue(rows[0][1].endswith("+00:00"))


if __name__ == "__main__":
    unittest.main()
