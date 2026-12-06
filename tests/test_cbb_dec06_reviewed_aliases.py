"""Pregame ESPN/NCAA field projections from the December 6, 2026 scoreboards.

ESPN SHA-256 079ff3e4a7eca7b9a8eb65b1a929630212ffa238f97bf2bc5fbdbd3f720461f6
NCAA SHA-256 2d22a7c2d2628bffea7863cfad967ec59d983f52c31914786a0d9d31f28ddb85
"""
import unittest
from unittest.mock import patch

from scripts import capture_cbb_daily as collector


# ESPN ID, location, short display, abbreviation, display name, NCAA short name, 6-char, SEO.
ROWS = [
    ('2453', 'North Alabama', 'North Alabama', 'UNA', 'North Alabama Lions',
     'North Ala.', 'N ALA', 'north-ala'),
    ('502', 'Calumet St. Joseph', 'Calumet', 'CSJ', 'Calumet St. Joseph Crimson Wave',
     'Calumet Col.', '', 'calumet-col'),
    ('124721', 'Life University', 'Life Univ', 'LIFE', 'Life University Running Eagles',
     'Life (GA)', '', 'life-ga'),
]


class DecemberSixReviewedAliases(unittest.TestCase):
    def test_three_source_identities_require_the_reviewed_tuple(self):
        for team_id, location, short, abbreviation, display, name, six, seo in ROWS:
            with self.subTest(team_id=team_id):
                team = dict(id=team_id, location=location, shortDisplayName=short,
                            abbreviation=abbreviation, displayName=display)
                ncaa = dict(nameShort=name, name6Char=six, name8Char='', seoname=seo)
                self.assertTrue(collector.same_team(team, ncaa))
                self.assertFalse(collector.same_team(dict(team, id='other'), ncaa))
                self.assertFalse(collector.same_team(team, dict(ncaa, seoname='other')))
                self.assertFalse(collector.same_team(team, dict(ncaa, nameShort='other')))
                with patch.dict(collector.REVIEWED_NCAA_ALIASES):
                    del collector.REVIEWED_NCAA_ALIASES[team_id]
                    self.assertFalse(collector.same_team(team, ncaa))

    def test_west_georgia_already_matches_by_source_abbreviation(self):
        west_georgia = dict(id='2698', location='West Georgia', shortDisplayName='West Georgia',
                            abbreviation='WGA', displayName='West Georgia Wolves')
        official = dict(nameShort='West Ga.', name6Char='W GA', name8Char='', seoname='west-ga')
        self.assertTrue(collector.same_team(west_georgia, official))
