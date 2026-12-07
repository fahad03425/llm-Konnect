// Paste the public HTTPS URL of the Windows setup.exe between the quotes.
const windowsInstallerUrl = "https://github.com/fahad03425/llm-Konnect/releases/download/v1.0.0/LLM-Konnect.Desktop_1.0.0_x64-setup.exe";

if (windowsInstallerUrl) {
  const installer = new URL(windowsInstallerUrl, document.baseURI);
  if (installer.protocol === "https:") {
    const button = document.querySelector("#download-button");
    const link = document.createElement("a");
    link.id = button.id;
    link.href = installer.href;
    link.innerHTML = button.innerHTML;
    button.replaceWith(link);
    document.querySelector("#download-status").hidden = true;
  }
}
