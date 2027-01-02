"""Plan a strictly increasing RPM publication; never publish from PRs or schedules."""
import importlib.util
import os
import re
from pathlib import Path
import subprocess


def decision(published, candidate):
    spec = importlib.util.spec_from_file_location('rpm_guard', Path(__file__).parent / 'fedora/verifier-revision-publication.py')
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    evr = guard.spec_evr(candidate)
    if not re.fullmatch(r'\d+\.\d+\.\d+', evr[1]) or not re.fullmatch(r'[1-9]\d*(?:\.\d+)*', evr[2]):
        return False
    compared = guard.compare_evr(evr, guard.spec_evr(published))
    if compared < 0:
        raise ValueError('Refusing an RPM downgrade')
    return compared > 0


def main():
    from stable_channel import stable_version
    publish = False
    if (os.environ.get('GITHUB_EVENT_NAME') in ('push', 'workflow_dispatch')
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and os.environ.get('COPR_COMMON_ENABLED') == 'true' and stable_version(Path.cwd())):
        subprocess.run(['git', 'fetch', 'origin', 'publication-commun'], check=True)
        published = subprocess.check_output(['git', 'show', 'FETCH_HEAD:packaging/fedora/mirivue-kde.spec'], text=True)
        candidate = Path('packaging/fedora/mirivue-kde.spec').read_text()
        if decision(published, candidate):
            spec = importlib.util.spec_from_file_location('stable_floor', Path(__file__).parent / 'fedora/stable_floor.py')
            gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
            publish, floor = gate.plan('mirivue-kde', gate.rpm.spec_evr(candidate), gate.rpm.spec_evr(published))
            print('Shared COPR floor: ' + floor)
    print('New RPM revision: ' + str(publish).lower())
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('publish=' + str(publish).lower() + '\n')


if __name__ == '__main__':
    main()
