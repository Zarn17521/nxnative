"""Guard the public iOS embedding contract without requiring an iOS device or game assets."""
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[3]
SOURCES = REPO / "dm/ios/Sources"


class EmbeddedRuntimeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.header = (SOURCES / "dm_ios_embedded_runtime.h").read_text()
        cls.main = (SOURCES / "main.m").read_text()

    def test_host_api_is_declared_and_implemented(self):
        for declaration in (
            "int dm_ios_runtime_set_paths(NSString *resourceRoot, NSString *documentsRoot);",
            "int dm_ios_runtime_prepare(void);",
            "UIViewController * _Nullable dm_ios_runtime_create_view_controller(void);",
            "pid_t dm_ios_runtime_process_id(void);",
        ):
            with self.subTest(declaration=declaration):
                self.assertIn(declaration, self.header)
                self.assertIn(declaration.split("(", 1)[0].split()[-1] + "(", self.main)

    def test_embedded_build_leaves_application_lifecycle_to_the_host(self):
        guard = "#if !defined(DM_IOS_EMBEDDED_RUNTIME)"
        end = "#endif // !DM_IOS_EMBEDDED_RUNTIME"
        self.assertIn(guard, self.main)
        self.assertIn(end, self.main)
        start = self.main.index(guard)
        finish = self.main.index(end, start)
        app = self.main.index("@interface App", start)
        entry = self.main.index("int main(int argc, char **argv)", start)
        self.assertLess(start, app)
        self.assertLess(app, entry)
        self.assertLess(entry, finish)
        self.assertIn("UIApplicationMain", self.main[entry:finish])

    def test_runtime_paths_are_validated_before_preparation(self):
        method = self.main[self.main.index("int dm_ios_runtime_set_paths("):
                           self.main.index("// Public host API. Compile this source", self.main.index("int dm_ios_runtime_set_paths("))]
        self.assertIn("if (g_runtime_prepared) return 0;", method)
        self.assertIn("resourceRoot.length == 0 || documentsRoot.length == 0", method)
        self.assertIn("fileExistsAtPath:resourceRoot isDirectory:&isDir", method)
        self.assertIn("fileExistsAtPath:documentsRoot isDirectory:&isDir", method)
        self.assertIn("stringByStandardizingPath", method)

    def test_host_can_prepare_embed_and_verify_its_own_pid(self):
        prepare = self.main[self.main.index("int dm_ios_runtime_prepare(void)"):
                            self.main.index("UIViewController *dm_ios_runtime_create_view_controller", self.main.index("int dm_ios_runtime_prepare(void)"))]
        controller = self.main[self.main.index("UIViewController *dm_ios_runtime_create_view_controller"):
                               self.main.index("pid_t dm_ios_runtime_process_id", self.main.index("UIViewController *dm_ios_runtime_create_view_controller"))]
        pid = self.main[self.main.index("pid_t dm_ios_runtime_process_id"):]
        self.assertIn("dispatch_once(&g_runtime_prepare_once", prepare)
        self.assertIn("g_boot_ok = boot_env()", prepare)
        self.assertIn("(void)dm_ios_runtime_prepare();", controller)
        self.assertIn("return front_ios_root();", controller)
        self.assertIn("return getpid();", pid)

    def test_xcodegen_exports_a_separate_host_linkable_framework(self):
        project = (REPO / "dm/ios/project.yml").read_text()
        runtime = project[project.index("  DmRuntime:"):project.index("schemes:")]
        self.assertIn("type: framework", runtime)
        self.assertIn("DM_IOS_EMBEDDED_RUNTIME=1", runtime)
        self.assertIn("path: Gen/embed.S", runtime)
        self.assertIn("path: Gen/src", runtime)
        self.assertIn("path: Gen/main/main.c", runtime)
        self.assertIn("type: folder", runtime)
        self.assertIn("path: Gen/dm", runtime)
        self.assertIn("DEFINES_MODULE: YES", runtime)
        self.assertIn("DmRuntime:", project[project.index("schemes:"):])
        self.assertNotIn("Gen/Assets.xcassets", runtime)
        self.assertNotIn("stage_resources.sh", runtime)

    def test_boot_uses_host_supplied_resource_and_documents_roots(self):
        boot = self.main[self.main.index("static int boot_env(void)"):
                         self.main.index("// Started from the record", self.main.index("static int boot_env(void)"))]
        self.assertIn("NSString *doc = dm_documents_root();", boot)
        self.assertIn("NSString *res = dm_resource_root();", boot)


if __name__ == "__main__":
    unittest.main()
