# LLM-Konnect website

## Preview

Open `public/index.html` in a browser. Every guide is a standalone HTML page in `public/guides`. The public site uses relative links and can also be served by any static file server with `public` as its root.

## Add the Windows installer

Upload the Windows setup executable to a public HTTPS download location. Paste its URL into `windowsInstallerUrl` in `public/assets/download.js`. With the value empty, the homepage shows a disabled download button and the text “Installer link coming soon”. Preview the homepage after changing the URL and check that the download opens.

## Deploy to Vercel

Import this Git repository into Vercel and select `website/LLM-Konnect` as the Root Directory. Use the Other framework preset. The checked-in `vercel.json` skips the build and serves `public`. After deploying, check the homepage and open a guide URL directly.

[Vercel build and root directory settings](https://vercel.com/docs/builds/configure-a-build)
