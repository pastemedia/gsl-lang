const { spawn } = require("child_process");
const vscode = require("vscode");

let serverProc = null;

function activate(context) {
  const output = vscode.window.createOutputChannel("GSL Language Server");
  const cmd = vscode.workspace.getConfiguration("gsl").get("pythonPath", "python3");

  const startCmd = vscode.commands.registerCommand("gsl.startLanguageServer", () => {
    if (serverProc) {
      vscode.window.showInformationMessage("GSL Language Server is already running.");
      return;
    }
    serverProc = spawn(cmd, ["-m", "gsl", "lsp"], { stdio: ["pipe", "pipe", "pipe"] });
    serverProc.stderr.on("data", (d) => output.append(d.toString()));
    serverProc.on("exit", () => {
      serverProc = null;
    });
    output.appendLine("Started GSL LSP via: " + cmd + " -m gsl lsp");
  });

  context.subscriptions.push(startCmd, output);
}

function deactivate() {
  if (serverProc) {
    serverProc.kill();
    serverProc = null;
  }
}

module.exports = { activate, deactivate };
