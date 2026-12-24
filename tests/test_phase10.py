"""Public-only Git scratch hardening. No candidate profile or remote calls."""
from test_operations import Fixture
from internship_matcher.operations.gitstore import OpsError

class GitConfigurationTests(Fixture):
    def test_local_include_or_credential_helper_is_rejected(self):
        self.store.read();config=self.store.scratch/'replica.git/config';original=config.read_text()
        for extra in ['\n[include]\n path = /tmp/untrusted\n','\n[credential]\n helper = !false\n','\n[url "https://untrusted.invalid/"]\n insteadOf = https://github.com/\n']:
            config.write_text(original+extra)
            with self.subTest(extra=extra.splitlines()[1]),self.assertRaises(OpsError) as e:self.store.read()
            self.assertEqual(e.exception.code,'unsafe_git_configuration')
    def test_symlinked_lock_rejected_without_modifying_target(self):
        self.store.read();target=self.root/'protected';target.write_bytes(b'unchanged');lock=self.store.scratch/'.replica.lock';lock.unlink();lock.symlink_to(target)
        with self.assertRaises(OpsError) as e:self.store.read()
        self.assertEqual(e.exception.code,'unsafe_git_lock');self.assertEqual(target.read_bytes(),b'unchanged')

    def test_only_trusted_scheduled_listener_can_poll(self):
        from internship_matcher.operations.workflow_guard import validate_event
        repo='Dellali-Chakib/Internship-Matcher'
        event={'schedule':'2-59/5 * * * *'}
        env=dict(GITHUB_REPOSITORY=repo,GITHUB_EVENT_NAME='schedule',GITHUB_REF='refs/heads/main',
                 GITHUB_ACTOR='Dellali-Chakib',GITHUB_RUN_ATTEMPT='1',
                 GITHUB_WORKFLOW_REF=repo+'/.github/workflows/listener.yml@refs/heads/main')
        def check(e,v):return validate_event(e,v,None,'public',allow_production=True)
        self.assertEqual(check(event,env)['mode'],'production')
        for key in env:
            with self.subTest(key=key),self.assertRaises(OpsError):check(event,{**env,key:'invalid'})
        with self.assertRaises(OpsError):check({**event,'inputs':{'mode':'production'}},env)
        with self.assertRaises(OpsError):validate_event(event,env,None,'public')
