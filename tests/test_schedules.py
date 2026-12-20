"""Expected reports from cron times, reporting history and repeated results."""

import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

from aiagentpm.queries import needs_check, temporal_status
from aiagentpm.schedules import cron, expectation, slots


def reports(*times, status='completed'):
    """Newest first, as the index returns them."""
    return [{'started_at': t, 'status': status,
             'indexed_time': datetime.fromisoformat(t).astimezone(UTC).isoformat()} for t in sorted(times, reverse=True)]


def when(value):
    return datetime.fromisoformat(value)


class CronTests(unittest.TestCase):
    def times(self, value, start, count):
        found = slots([cron(value)], when(start), UTC)
        return [next(found).strftime('%m-%d %H:%M') for _ in range(count)]

    def test_lists_ranges_steps_and_names(self):
        self.assertEqual(self.times('0 9 * * 2,6', '2026-06-02T10:00Z', 3), ['06-06 09:00', '06-09 09:00', '06-13 09:00'])
        self.assertEqual(self.times('*/30 8-9 * jun mon-fri', '2026-06-05T08:40Z', 3), ['06-05 09:00', '06-05 09:30', '06-08 08:00'])
        self.assertEqual(self.times('0 9 2-31/2 * *', '2026-06-28T10:00Z', 2), ['06-30 09:00', '07-02 09:00'])
        self.assertEqual(self.times('0 0 * * 7', '2026-06-01T00:00Z', 1), ['06-07 00:00'])

    def test_either_day_field_matches_when_both_are_set(self):
        self.assertEqual(self.times('0 9 10 * 1', '2026-06-02T00:00Z', 3), ['06-08 09:00', '06-10 09:00', '06-15 09:00'])

    def test_invalid_expressions_are_ignored(self):
        for value in (None, '', '0 9 * *', '60 9 * * *', '0 9 * * 8', '0 9 5-2 * *', '*/0 * * * *', '0 9 L * *', 'daily at nine ok yes'):
            self.assertIsNone(cron(value), value)

    def test_impossible_date_ends(self):
        self.assertEqual(list(slots([cron('0 9 31 2 *')], when('2026-06-01T00:00Z'), UTC)), [])


class ExpectationTests(unittest.TestCase):
    weekly = {'type': 'scheduled', 'cron': '0 9 * * 2,6', 'timezone': 'Asia/Bangkok', 'detect_missing': False}

    def test_names_each_unreported_time(self):
        runs = reports('2026-06-02T09:01:00+07:00')
        now = when('2026-06-10T12:00:00+07:00')
        state, report, missed = temporal_status({'schedule': self.weekly}, runs, now=now)
        self.assertEqual((state, missed), ('missed', True))
        check = needs_check(runs, report, missed)
        self.assertEqual(check['unreported'], ['2026-06-06T02:00:00.000000Z', '2026-06-09T02:00:00.000000Z'])
        self.assertEqual(check['failed'], 0)

    def test_grace_and_an_early_start(self):
        runs = reports('2026-06-02T08:55:00+07:00')
        due = when('2026-06-06T11:00:00+07:00')
        self.assertEqual(temporal_status({'schedule': self.weekly}, runs, now=due)[0], 'normal')
        self.assertEqual(temporal_status({'schedule': self.weekly}, runs, now=due + timedelta(seconds=1))[0], 'missed')

    def test_zone_data_missing_on_this_computer(self):
        now = when('2026-06-10T12:00:00+07:00')
        with patch('aiagentpm.schedules.ZoneInfo', side_effect=ZoneInfoNotFoundError('none')):
            offset = expectation(self.weekly, reports('2026-06-02T09:01:00+07:00'), now)
            self.assertEqual(offset['expected'], when('2026-06-06T02:00:00Z'))
            # An agent that reports in UTC gives no hint about the zone, so nothing is assumed.
            self.assertIsNone(expectation(self.weekly, reports('2026-06-02T02:01:00Z'), now))

    def test_modes_share_one_expectation(self):
        schedule = {'type': 'scheduled', 'timezone': 'UTC', 'modes': [{'cron': '0 9 * * *'}, {'cron': '0 15 * * 4'}, 'skip', {}]}
        report = expectation(schedule, reports('2026-06-04T09:01:00Z'), when('2026-06-04T10:00:00Z'))
        self.assertEqual(report['expected'], when('2026-06-04T15:00:00Z'))

    def test_prose_schedule_uses_reporting_history(self):
        schedule = {'type': 'scheduled', 'description': 'Even dates', 'detect_missing': False}
        runs = reports(*(f'2026-06-{day:02}T09:00:00Z' for day in (1, 3, 5, 9, 11)))
        self.assertEqual(temporal_status({'schedule': schedule}, runs, now=when('2026-06-17T09:00:00Z'))[0], 'normal')
        state, report, _ = temporal_status({'schedule': schedule}, runs, now=when('2026-06-17T09:00:01Z'))
        self.assertEqual((state, report['basis'], report['usual_gap_days']), ('missed', 'history', 4))
        self.assertEqual(temporal_status({'schedule': schedule}, runs[:4], now=when('2026-12-01T00:00:00Z'))[0], 'unknown')

    def test_no_reports_is_unknown(self):
        self.assertEqual(temporal_status({'schedule': self.weekly}, [], now=when('2026-06-10T00:00:00Z'))[0], 'unknown')

    def test_repeated_partial_and_failed_runs(self):
        partial = reports('2026-06-01T09:00:00Z', '2026-06-02T09:00:00Z', status='partial')
        self.assertIsNone(needs_check(partial, None, False))
        partial += reports('2026-05-31T09:00:00Z', status='partial') + reports('2026-05-30T09:00:00Z')
        self.assertEqual(needs_check(partial, None, False)['partial'], 3)
        self.assertEqual(needs_check(reports('2026-06-01T09:00:00Z', '2026-06-02T09:00:00Z', status='failed'), None, False)['failed'], 2)


if __name__ == '__main__':
    unittest.main()
