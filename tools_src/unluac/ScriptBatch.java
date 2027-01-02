// SPDX-License-Identifier: GPL-3.0-or-later
// Converts a folder of compiled Lua 5.3 files in one Java run (starting Java per file is slow).
// Usage: java -cp <unluac.jar><path separator>. ScriptBatch <in folder> <out folder>
// Build: javac --release 8 -cp data/lua/unluac.jar -d data/lua tools_src/unluac/ScriptBatch.java
import java.io.File;
import java.util.Arrays;

public class ScriptBatch {
    public static void main(String[] args) {
        File[] files = new File(args[0]).listFiles();
        Arrays.stream(files).parallel().forEach(file -> {
            try {
                unluac.Main.decompile(file.getPath(), new File(args[1], file.getName()).getPath(), new unluac.Configuration());
            } catch (Throwable error) {
                String text = String.valueOf(error).replace('\n', ' ').replace('\r', ' ');
                synchronized (ScriptBatch.class) {
                    System.out.println("ERROR " + file.getName() + " " + text);
                }
            }
        });
    }
}
