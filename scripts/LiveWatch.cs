using System;

internal static class Launcher {
    [STAThread]
    private static int Main(string[] args) {
        return Bootstrap.Run("LiveWatch",args);
    }
}
