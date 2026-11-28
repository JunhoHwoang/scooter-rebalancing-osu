import unittest

import collect


class RowsTest(unittest.TestCase):
    def test_keeps_every_vehicle_and_blanks_missing_fields(self):
        feed = {"last_updated": 100, "data": {"bikes": [
            {"bike_id": "a", "lat": 40.0, "lon": -83.02, "vehicle_type_id": "1",
             "current_range_meters": 5, "is_reserved": False, "is_disabled": False, "pricing_plan_id": "283",
             "rental_uris": {"ios": "https://example.test/?adj_t=x&number=2009036"}},
            {"bike_id": "no-position"},
        ]}}
        self.assertEqual(collect.rows(feed), [
            [100, "a", 40.0, -83.02, "1", 5, False, False, "283", "2009036"],
            [100, "no-position"] + [None] * 8,
        ])


if __name__ == "__main__":
    unittest.main()
