# Dashboard design and stylesheet build

The dashboard uses a light, warm palette: paper `#f5f5f0`, charcoal `#202923`,
forest green `#27634b`, and white surfaces. Error and warning colours retain
their meaning. The console keeps a dark reading surface.

## Files

- `dashboard/templates/base.html`: shared navigation, page headings and layout.
- `dashboard/templates/_icons.html`: embedded SVG symbols, no external icon font.
- `dashboard/static/js/dashboard.js`: responsive navigation, label associations and dialog keyboard handling.
- `dashboard/static/css/source.css`: editable components and theme styles.
- `dashboard/static/css/dashboard.css`: compiled stylesheet, committed for deployment.
- `tools/dashboard/tailwind.config.cjs`: template scanning and palette configuration.

The existing Flask endpoints, form names and credential handling are retained.
The overview describes the saved automation setting as Enabled or Paused;
it does not infer worker liveness or HTTPS from a decorative badge.

## Rebuild after template or CSS changes

From `tools/dashboard`:

```powershell
npm ci
npm run build
```

Node is a development-only dependency. The Python container serves the compiled
CSS directly; no Node server or CDN is required. `node_modules` and the build
tool directory are excluded from the Docker image.

## Verification

Use synthetic data and isolated environment/database paths for UI previews.
Never start a second live bot to preview the dashboard. Check login, overview,
channels, categories and edit dialog, flash deals, instant post, settings,
history, job details, and console at desktop, tablet and phone widths. Include
both empty and populated history; tables should scroll internally on phones.

Existing installations may need their dashboard process restarted to load
updated Jinja templates. Hard-refresh the browser after the restart to replace
cached CSS. The redesign itself does not deploy the application or restart a
running worker.
