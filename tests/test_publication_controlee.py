"""Automatic versioned publication keeps full validation and main-only environments."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github' / 'workflows'
GUARD = ROOT / 'packaging' / 'fedora' / 'verifier-revision-publication.py'
spec = importlib.util.spec_from_file_location('verifier_revision', GUARD)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)

PUBLISHING = re.compile(r'git push|gh release (upload|create|edit)|copr-cli|curl[^\n]*webhook')


def workflow(name):
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))
    data['on'] = data.get('on', data.get(True))   # YAML 1.1 reads "on" as True
    return data


def evaluate(condition, context):
    """Evaluate the restricted GitHub expressions used by publish jobs.

    Only terms "name == 'value'" or "name != 'value'" joined by && are allowed;
    anything else (||, !, functions) is rejected so a weaker condition cannot
    slip in unnoticed.
    """
    text = ' '.join(str(condition).replace('${{', '').replace('}}', '').split())
    if '||' in text or re.search(r'!(?!=)', text) or '(' in text:
        raise AssertionError(f'condition non restreinte : {text}')
    result = True
    for term in text.split('&&'):
        match = re.fullmatch(r"\s*([\w.]+)\s*(==|!=)\s*'([^']*)'\s*", term)
        if not match:
            raise AssertionError(f'terme non pris en charge : {term!r}')
        name, operator, value = match.groups()
        actual = context.get(name, '')
        result = result and ((actual == value) if operator == '==' else (actual != value))
    return result


def events(inputs_key, extra=None):
    """GitHub contexts that must never publish, and the single one that may."""
    extra = extra or {}
    denied = {
        'fusion dans main (push)': {'github.event_name': 'push', 'github.ref': 'refs/heads/main'},
        'pull request': {'github.event_name': 'pull_request', 'github.ref': 'refs/pull/7/merge'},
        'planification': {'github.event_name': 'schedule', 'github.ref': 'refs/heads/main'},
        'release publiée': {'github.event_name': 'release', 'github.ref': 'refs/tags/v1.0.0-beta.6'},
        'push de tag': {'github.event_name': 'push', 'github.ref': 'refs/tags/v1.0.0-beta.6'},
        'manuel sans confirmation': {'github.event_name': 'workflow_dispatch', 'github.ref': 'refs/heads/main', **extra},
        'manuel, confirmation inexacte': {'github.event_name': 'workflow_dispatch', 'github.ref': 'refs/heads/main',
                                          inputs_key: 'publier', **extra},
        'manuel depuis une autre branche': {'github.event_name': 'workflow_dispatch',
                                            'github.ref': 'refs/heads/preparation/beta6-kio-securite',
                                            inputs_key: 'PUBLIER', **extra},
    }
    allowed = {'github.event_name': 'workflow_dispatch', 'github.ref': 'refs/heads/main',
               inputs_key: 'PUBLIER', **extra}
    return denied, allowed


class TestAutomaticPublication(unittest.TestCase):
    def test_already_published_and_stale_run_cannot_prepare_an_upload(self):
        script = workflow('fedora-package.yml')['jobs']['publish']['steps'][1]['run']
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            remote = root / 'remote.git'
            work = root / 'work'
            work.mkdir()
            def git(*args):
                return subprocess.check_output(['git', *map(str, args)], cwd=work,
                                               stderr=subprocess.DEVNULL, text=True).strip()
            git('init', '--bare', remote)
            git('init', '--initial-branch=main')
            git('remote', 'add', 'origin', remote)
            def commit(message):
                git('-c', 'user.name=Publication test', '-c', 'user.email=publication@example.invalid',
                    '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-m', message)
                return git('rev-parse', 'HEAD')
            tested = commit('Published candidate')
            git('push', 'origin', 'main:main', 'main:publication', 'main:publication-commun')
            output = root / 'output'
            env = dict(os.environ, TESTED_COMMIT=tested, GITHUB_OUTPUT=str(output), RUNNER_TEMP=str(root))
            subprocess.run(['bash', '-e', '-c', script], cwd=work, env=env,
                           capture_output=True, text=True, check=True)
            self.assertEqual(output.read_text().strip(), 'prepare=false')
            self.assertEqual(git('ls-remote', 'origin', 'refs/heads/publication-commun').split()[0], tested)
            self.assertEqual(git('ls-remote', 'origin', 'refs/heads/publication').split()[0], tested)
            commit('New main must pass its own qualification')
            git('push', 'origin', 'main:main')
            output.write_text('')
            subprocess.run(['bash', '-e', '-c', script], cwd=work, env=env,
                           capture_output=True, text=True, check=True)
            self.assertEqual(output.read_text().strip(), 'prepare=false')
            self.assertEqual(git('ls-remote', 'origin', 'refs/heads/publication-commun').split()[0], tested)
            self.assertEqual(git('ls-remote', 'origin', 'refs/heads/publication').split()[0], tested)

    def test_copr_requires_every_stable_qualification(self):
        jobs = workflow('fedora-package.yml')['jobs']
        job = jobs['publish']
        expected = {'publication-plan', 'rpm', 'python', 'testlab', 'testlab-wayland',
                    'qualification-complete', 'plasma-vm', 'medias-session', 'fichiers-images', 'admin-polkit-vm'}
        self.assertEqual(set(job['needs']), expected)
        self.assertNotRegex(job['if'], r'always|failure|cancelled|success|!')
        self.assertEqual(job['environment'], 'publication-copr')
        self.assertIn("needs.publication-plan.outputs.publish == 'true'", job['if'])
        for name in expected - {'rpm'}:
            self.assertNotIn('continue-on-error', jobs[name])
        script = '\n'.join(step.get('run', '') for step in job['steps'])
        self.assertIn('git rev-parse origin/main', script)
        self.assertIn('git merge-base --is-ancestor origin/publication-commun', script)
        self.assertIn('verifier-revision-publication.py', script)
        self.assertIn('stable_floor.py', script)
        self.assertIn('preparer_artifact_copr.sh', script)
        helper = (ROOT / 'packaging' / 'preparer_artifact_copr.sh').read_text()
        self.assertIn('preparer_envoi_copr.py', helper)
        self.assertNotIn('git push', helper)
        qualification = workflow('qualifier-copr-sources.yml')['jobs']['verify-exact-docker-artifact']
        self.assertIn('preparer_artifact_copr.sh', '\n'.join(step.get('run','') for step in qualification['steps']))
        self.assertNotIn('git push', script)
        self.assertEqual(job['permissions']['contents'], 'read')
        self.assertTrue(any(step.get('uses','').startswith('actions/upload-artifact') for step in job['steps']))

    def test_arch_build_cannot_publish(self):
        data = workflow('arch-package.yml')
        self.assertNotIn('publish', data['jobs'])
        self.assertNotIn('PUBLIER', str(data))

    def test_release_accepts_only_successful_main_push_workflows(self):
        data = workflow('release-automatique.yml')
        self.assertEqual(set(data['on']['workflow_run']['workflows']),
                         {'RPM Fedora et documentation installée', 'Paquet CachyOS et Arch Linux'})
        condition = data['jobs']['plan']['if']
        self.assertIn("github.event.workflow_run.event == 'push'", condition)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", condition)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", condition)
        publish = data['jobs']['publish']
        self.assertEqual(publish['environment'], 'publication-arch')
        self.assertIn("github.ref == 'refs/heads/main'", publish['if'])
        self.assertIn("needs.plan.outputs.publish == 'true'", publish['if'])
        downloads = [s for s in publish['steps'] if s.get('uses', '').startswith('actions/download-artifact')]
        self.assertEqual(downloads[1]['with']['run-id'], '${{ needs.plan.outputs.arch_run }}')
        self.assertNotIn('pull_request_target', data['on'])



ENV_TOOL = ROOT / 'packaging' / 'environnements-publication.py'
env_spec = importlib.util.spec_from_file_location('environnements_publication', ENV_TOOL)
environnements = importlib.util.module_from_spec(env_spec)
env_spec.loader.exec_module(environnements)


class TestEnvironmentRules(unittest.TestCase):
    MAINTAINER = 42

    def environment(self, reviewers=(), prevent=False, timer=0, bypass=False, custom=True):
        rules = [{'type': 'required_reviewers', 'prevent_self_review': prevent,
                  'reviewers': [{'type': kind, 'reviewer': {'id': ident, 'login': f'compte{ident}'}}
                                for kind, ident in reviewers]}]
        if timer:
            rules.append({'type': 'wait_timer', 'wait_timer': timer})
        return {'protection_rules': rules, 'can_admins_bypass': bypass,
                'deployment_branch_policy': {'protected_branches': not custom, 'custom_branch_policies': custom}}

    def branches(self, *policies):
        return {'branch_policies': [{'type': kind, 'name': name} for kind, name in policies]}

    def analyse(self, environment, branches):
        return environnements.analyse(environment, branches, self.MAINTAINER)

    def test_compliant_environment(self):
        self.assertEqual(self.analyse(self.environment(), self.branches(('branch', 'main'))), ([], []))

    def test_branch_requires_pr_history_and_the_strict_signed_repository_check(self):
        rules = json.loads((ROOT / 'packaging/protection-mirivue-arch.json').read_text())['rules']
        self.assertEqual(environnements.branch_problems(rules), [])
        for missing in ('pull_request', 'deletion', 'non_fast_forward', 'required_status_checks'):
            with self.subTest(missing=missing):
                self.assertTrue(environnements.branch_problems([r for r in rules if r['type'] != missing]))
        rules[-1]['parameters']['required_status_checks'][0]['integration_id'] = 123
        self.assertTrue(environnements.branch_problems(rules))

    def test_absent_environment_is_only_created_by_apply(self):
        self.assertEqual(self.analyse(None, None), ([], ['environnement absent']))

    def test_other_reviewers_block_apply_instead_of_being_replaced(self):
        blocking, _ = self.analyse(self.environment(reviewers=(('User', 42), ('User', 7), ('Team', 9))),
                                   self.branches(('branch', 'main')))
        self.assertTrue(any('autres approbateurs' in item for item in blocking), blocking)

    def test_other_branch_or_tag_policies_block_apply(self):
        for extra in (('branch', 'dev'), ('tag', 'v*')):
            with self.subTest(extra=extra):
                blocking, _ = self.analyse(self.environment(), self.branches(('branch', 'main'), extra))
                self.assertTrue(any('autres règles' in item for item in blocking), blocking)

    def test_admin_bypass_is_reported_as_blocking(self):
        blocking, _ = self.analyse(self.environment(bypass=True), self.branches(('branch', 'main')))
        self.assertTrue(any('administrateurs' in item for item in blocking), blocking)

    def test_safe_differences_are_fixable(self):
        for environment, branches, expected in (
                (self.environment(timer=10), self.branches(('branch', 'main')), 'délai'),
                (self.environment(custom=False), self.branches(), 'non limité'),
                (self.environment(), self.branches(), 'main non déclarée'),
                (self.environment(reviewers=(('User', 42),)), self.branches(('branch', 'main')), 'manuelle')):
            with self.subTest(expected=expected):
                blocking, fixable = self.analyse(environment, branches)
                self.assertEqual(blocking, [])
                self.assertTrue(any(expected in item for item in fixable), fixable)


class TestRpmReleaseGuard(unittest.TestCase):
    def test_rpmvercmp_cases(self):
        cases = [
            ('1.0', '1.0', 0), ('1.0', '1.1', -1), ('1.10', '1.9', 1), ('1.0a', '1.0', 1),
            ('1.0~rc1', '1.0', -1), ('1.0~rc1', '1.0~rc2', -1), ('1.0^git1', '1.0', 1),
            ('1.0^git1', '1.0.1', -1), ('0.201.beta6.1', '0.200.beta5.3', 1),
            ('0.200.beta5.3', '0.200.beta5.3', 0), ('0.199.beta4.2', '0.200.beta5.3', -1),
            ('1.01', '1.1', 0), ('1.0_1', '1.0.1', 0), ('a', '1', -1),
        ]
        for left, right, expected in cases:
            with self.subTest(left=left, right=right):
                self.assertEqual(verifier.rpmvercmp(left, right), expected)
                self.assertEqual(verifier.rpmvercmp(right, left), -expected)

    def test_epoch_dominates(self):
        self.assertEqual(verifier.compare_evr(('1', '0.1', '1'), ('0', '9.9', '9')), 1)
        self.assertEqual(verifier.compare_evr(('0', '9.9', '9'), ('1', '0.1', '1')), -1)

    def test_matches_librpm_when_available(self):
        try:
            import rpm
        except ImportError:
            self.skipTest('python3-rpm absent')
        import random
        generator = random.Random(8)
        pieces = ['0', '1', '9', '10', '01', 'a', 'beta', 'rc', '.', '_', '~', '^']
        build = lambda: ''.join(generator.choice(pieces) for _ in range(generator.randint(1, 5)))
        for _ in range(3000):
            left = (str(generator.randint(0, 1)), build(), build())
            right = (str(generator.randint(0, 1)), build(), build())
            self.assertEqual(verifier.compare_evr(left, right), rpm.labelCompare(left, right), (left, right))

    def run_guard(self, published, candidate):
        with tempfile.TemporaryDirectory() as directory:
            old, new = Path(directory) / 'publie.spec', Path(directory) / 'candidat.spec'
            old.write_text(published)
            new.write_text(candidate)
            return subprocess.run([sys.executable, str(GUARD), str(old), str(new)],
                                  capture_output=True, text=True, timeout=30).returncode

    def spec(self, release, version='1.0.0', epoch=None):
        return (f'Name: mirivue-kde\n' + (f'Epoch: {epoch}\n' if epoch else '')
                + f'Version: {version}\nRelease: {release}%{{?dist}}\n')

    def test_guard_refuses_equal_and_lower_and_accepts_higher(self):
        self.assertEqual(self.run_guard(self.spec('0.200.beta5.3'), self.spec('0.200.beta5.3')), 1)
        self.assertEqual(self.run_guard(self.spec('0.200.beta5.3'), self.spec('0.199.beta4.2')), 1)
        self.assertEqual(self.run_guard(self.spec('0.200.beta5.3'), self.spec('0.201.beta6.1')), 0)
        self.assertEqual(self.run_guard(self.spec('9', version='2.0'), self.spec('1', version='1.0', epoch=1)), 0)

    def test_guard_refuses_unreadable_or_macro_versions(self):
        self.assertEqual(self.run_guard(self.spec('0.200.beta5.3'), 'Name: x\n'), 2)
        self.assertEqual(self.run_guard(self.spec('0.200.beta5.3'), self.spec('%{rel}')), 2)

    def test_current_spec_is_readable(self):
        evr = verifier.spec_evr((ROOT / 'packaging' / 'fedora' / 'mirivue-kde.spec').read_text())
        self.assertNotIn('%', ''.join(evr))


if __name__ == '__main__':
    unittest.main()
