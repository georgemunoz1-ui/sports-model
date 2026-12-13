import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.recovery_capture import capture

URL="https://cdn.wnba.com/static/json/staticData/scheduleLeagueV2.json"

class Response:
    status=200
    url=URL
    def __init__(self,body,ctype):
        self.body=body;self.headers={"Content-Type":ctype}
    def read(self,n):return self.body
    def __enter__(self):return self
    def __exit__(self,*_):return False

class SourceTransportTests(unittest.TestCase):
    def capture(self,body,ctype):
        with tempfile.TemporaryDirectory() as d, patch("urllib.request.urlopen",return_value=Response(body,ctype)):
            r,data=capture(Path(d),("wnba","official_schedule",URL,1))
            self.assertEqual((Path(d)/r["raw_path"]).read_bytes(),body)
            self.assertEqual(r["raw_sha256"],hashlib.sha256(body).hexdigest())
            return r,data
    def test_html_200_is_failed_not_empty(self):
        r,data=self.capture(b"<!doctype html><html>service unavailable</html>","text/html")
        self.assertEqual((r["http_status"],r["status"],r["parse_status"]),(200,"FAILED","NON_JSON_HTML"))
        self.assertIsNone(data)
        self.assertFalse(r["historical_pregame_eligibility"])
    def test_invalid_json(self):
        r,data=self.capture(b"not json","application/json")
        self.assertEqual(r["parse_status"],"NON_JSON_INVALID");self.assertEqual(r["status"],"FAILED");self.assertIsNone(data)
    def test_json_error_envelope_is_not_schedule(self):
        for obj in ({"error":"unavailable"},{},{"leagueSchedule":{}},[]):
            r,data=self.capture(json.dumps(obj).encode(),"application/json")
            self.assertEqual(r["parse_status"],"WNBA_SCHEDULE_SCHEMA_INVALID");self.assertEqual(r["status"],"FAILED");self.assertIsNone(data)
    def test_valid_shape_source_only(self):
        r,data=self.capture(b'{"leagueSchedule":{"gameDates":[]}}',"application/json")
        self.assertEqual(r["status"],"CAPTURED");self.assertEqual(r["parse_status"],"JSON_PARSED")
        self.assertEqual(data["leagueSchedule"]["gameDates"],[])
        self.assertFalse(r["historical_pregame_eligibility"])
        # Shape-valid transport alone never attests league-wide emptiness.
if __name__=="__main__":unittest.main()
