import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import score as S  # noqa: E402


def item(req, priority='general', status='match', required=False, **kw):
    base = {'requirement': req, 'source': 'JD: ' + req, 'evidence': '证据',
            'priority': priority, 'status': status, 'required': required}
    base.update(kw)
    return base


class ScoreTests(unittest.TestCase):
    def test_full_score(self):
        r = S.score({'requirements': [item('要求甲'), item('要求乙', 'core')]})
        self.assertEqual(r['score'], 100)
        self.assertFalse(r['hard_requirement_unmet'])

    def test_zero_score(self):
        r = S.score({'requirements': [item('要求甲', status='unknown')]})
        self.assertEqual(r['score'], 0)

    def test_half_rounds_up(self):
        # 4 match + 2 partial（共 5 分）/ 8 项 = 62.5 → 四舍五入为 63
        reqs = [item('要求甲'), item('要求乙', status='partial'),
                item('要求丙', status='partial'), item('要求丁', status='unknown'),
                item('要求戊', status='match'), item('要求己', status='match'),
                item('要求庚', status='match'), item('要求辛', status='unknown')]
        self.assertEqual(S.score({'requirements': reqs})['score'], 63)

    def test_example_file(self):
        data = json.loads((ROOT / 'examples' / 'score-input.json').read_text(encoding='utf-8'))
        r = S.score(data)
        self.assertEqual(r['score'], 56)
        self.assertTrue(r['hard_requirement_unmet'])
        self.assertEqual(len(r['required_evidence_gaps']), 1)
        self.assertTrue(r['jd_coverage']['provided'])
        self.assertEqual(r['jd_coverage']['covered'], 4)

    def test_na_excluded_from_denominator(self):
        r = S.score({'requirements': [
            item('要求甲'), item('要求乙', status='na', na_reason='与岗位无关')]})
        self.assertEqual(r['score'], 100)
        self.assertEqual(r['total_weight'], 1)

    def test_all_na_fails(self):
        with self.assertRaises(ValueError):
            S.score({'requirements': [item('要求甲', status='na', na_reason='与岗位无关')]})

    def test_bonus_weight(self):
        r = S.score({'requirements': [item('要求甲'), item('要求乙', 'bonus', 'unknown')]})
        self.assertEqual(r['score'], 67)  # 1 / 1.5

    def test_bonus_cannot_be_required(self):
        with self.assertRaises(ValueError):
            S.score({'requirements': [item('要求甲', 'bonus', required=True)]})

    def test_required_cannot_be_na(self):
        with self.assertRaises(ValueError):
            S.score({'requirements': [
                item('要求甲', status='na', required=True, na_reason='与岗位无关')]})

    def test_na_requires_reason(self):
        with self.assertRaises(ValueError):
            S.score({'requirements': [item('要求甲', status='na')]})

    def test_required_not_met_is_separate_from_evidence_gap(self):
        r = S.score({'requirements': [
            item('要求甲', required=True),
            item('要求乙', status='not_met', required=True)]})
        self.assertEqual(r['score'], 50)
        self.assertEqual(len(r['required_not_met']), 1)
        self.assertEqual(r['required_evidence_gaps'], [])
        self.assertTrue(r['hard_requirement_unmet'])

    def test_missing_source_rejected(self):
        bad = item('要求甲')
        del bad['source']
        with self.assertRaises(ValueError):
            S.score({'requirements': [bad]})

    def test_exact_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            S.score({'requirements': [item('熟悉 Python'), item('熟悉python')]})

    def test_similar_warning(self):
        r = S.score({'requirements': [item('熟悉 Python 后端开发并具备工程实践'),
                                      item('熟悉 Python 后端开发并具备工程实践能力')]})
        self.assertTrue(r['duplicate_warnings'])

    def test_technical_symbols_are_not_merged(self):
        r = S.score({'requirements': [item('熟悉 C'), item('熟悉 C++'), item('熟悉 C#')]})
        self.assertEqual(r['score'], 100)
        self.assertEqual(len(r['requirements']), 3)
        self.assertEqual(r['duplicate_warnings'], [])

    def test_cjk_short_near_duplicate_detected(self):
        r = S.score({'requirements': [item('熟悉高并发架构'), item('熟悉高并发架构设计')]})
        self.assertEqual(len(r['duplicate_warnings']), 1)

    def test_cjk_short_similarity_detected(self):
        r = S.score({'requirements': [item('具备团队协作能力'), item('具备良好的团队协作能力')]})
        self.assertEqual(len(r['duplicate_warnings']), 1)

    def test_tech_token_prefix_not_false_positive(self):
        r = S.score({'requirements': [item('熟悉 Java 服务端开发'), item('熟悉 JavaScript 服务端开发')]})
        self.assertEqual(r['duplicate_warnings'], [])

    def test_confirmed_distinct_clears_warning_and_passes_strict(self):
        data = {
            'jd_requirements': [
                {'id': 'J1', 'text': '熟悉 React 前端框架及工程化体系建设经验'},
                {'id': 'J2', 'text': '熟悉 Vue 前端框架及工程化体系建设经验'},
            ],
            'requirements': [
                item('熟悉 React 前端框架及工程化体系建设经验', jd_ids=['J1']),
                item('熟悉 Vue 前端框架及工程化体系建设经验', jd_ids=['J2']),
            ],
            'confirmed_distinct': [
                {
                    'requirements': [
                        '熟悉 React 前端框架及工程化体系建设经验',
                        '熟悉 Vue 前端框架及工程化体系建设经验',
                    ],
                    'reason': 'React 与 Vue 为两项独立的前端框架要求',
                }
            ],
        }
        r = S.score(data)
        self.assertEqual(r['duplicate_warnings'], [])
        self.assertEqual(len(r['confirmed_distinct']), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'distinct.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'score.py'), str(path), '--strict'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0)

    def test_confirmed_distinct_validation(self):
        base = {'requirements': [item('要求甲'), item('要求乙')]}
        # 缺 reason
        with self.assertRaises(ValueError):
            S.score({**base, 'confirmed_distinct': [{'requirements': ['要求甲', '要求乙'], 'reason': '  '}]})
        # 引用不存在的要求
        with self.assertRaises(ValueError):
            S.score({**base, 'confirmed_distinct': [{'requirements': ['要求甲', '要求丙'], 'reason': '独立'}]})
        # 两条要求相同
        with self.assertRaises(ValueError):
            S.score({**base, 'confirmed_distinct': [{'requirements': ['要求甲', '要求甲'], 'reason': '独立'}]})

    def test_complete_jd_coverage(self):
        data = {
            'jd_requirements': [
                {'id': 'J1', 'text': '要求甲'},
                {'id': 'J2', 'text': '要求乙'},
            ],
            'requirements': [
                item('要求甲', jd_ids=['J1']),
                item('要求乙', jd_ids=['J2']),
            ],
        }
        r = S.score(data)
        self.assertTrue(r['jd_coverage']['provided'])
        self.assertEqual(r['jd_coverage']['total'], 2)
        self.assertEqual(r['jd_coverage']['covered'], 2)
        self.assertEqual(r['jd_coverage']['uncovered'], [])

    def test_uncovered_jd_requirement_is_reported(self):
        data = {
            'jd_requirements': [
                {'id': 'J1', 'text': '要求甲'},
                {'id': 'J2', 'text': '要求乙'},
            ],
            'requirements': [item('要求甲', jd_ids=['J1'])],
        }
        r = S.score(data)
        self.assertEqual(r['jd_coverage']['covered'], 1)
        self.assertEqual(r['jd_coverage']['uncovered'],
                         [{'id': 'J2', 'text': '要求乙'}])

    def test_jd_ids_required_when_inventory_provided(self):
        data = {
            'jd_requirements': [{'id': 'J1', 'text': '要求甲'}],
            'requirements': [item('要求甲')],
        }
        with self.assertRaises(ValueError):
            S.score(data)

    def test_unknown_jd_reference_rejected(self):
        data = {
            'jd_requirements': [{'id': 'J1', 'text': '要求甲'}],
            'requirements': [item('要求甲', jd_ids=['J9'])],
        }
        with self.assertRaises(ValueError):
            S.score(data)

    def test_jd_requirement_mapped_twice_rejected(self):
        data = {
            'jd_requirements': [{'id': 'J1', 'text': '要求甲'}],
            'requirements': [
                item('要求甲', jd_ids=['J1']),
                item('要求乙', jd_ids=['J1']),
            ],
        }
        with self.assertRaises(ValueError):
            S.score(data)

    def test_cli_strict_exit_code(self):
        data = {
            'jd_requirements': [
                {'id': 'J1', 'text': '熟悉 Python 后端开发并具备工程实践'},
                {'id': 'J2', 'text': '熟悉 Python 后端开发并具备工程实践能力'},
            ],
            'requirements': [
                item('熟悉 Python 后端开发并具备工程实践', jd_ids=['J1']),
                item('熟悉 Python 后端开发并具备工程实践能力', jd_ids=['J2']),
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'strict.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'score.py'), str(path), '--strict'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3)

    def test_cli_strict_requires_jd_inventory(self):
        data = {'requirements': [item('要求甲')]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'strict.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'score.py'), str(path), '--strict'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3)

    def test_cli_strict_complete_coverage_succeeds(self):
        data = {
            'jd_requirements': [{'id': 'J1', 'text': '要求甲'}],
            'requirements': [item('要求甲', jd_ids=['J1'])],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'strict.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'score.py'), str(path), '--strict'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0)

    def test_cli_strict_fails_on_uncovered_jd(self):
        data = {
            'jd_requirements': [
                {'id': 'J1', 'text': '要求甲'},
                {'id': 'J2', 'text': '要求乙'},
            ],
            'requirements': [item('要求甲', jd_ids=['J1'])],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'strict.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'score.py'), str(path), '--strict'],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3)


if __name__ == '__main__':
    unittest.main()
