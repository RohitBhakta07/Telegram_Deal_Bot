module.exports = {
  content: {relative: true, files: ['../../dashboard/templates/**/*.html', '../../dashboard/static/js/**/*.js']},
  theme: {extend: {
    colors: {
      primary: '#a1eb33',      /* hsl(84,82%,56%) lime */
      ink: 'hsl(150,12%,95%)',
      card: 'hsl(160,12%,15%)',
      slate: {
        50: '#f8fafc',
        100: '#f1f5f9',
        200: '#e2e8f0',
        300: '#cbd5e1',
        400: '#94a3b8',
        500: '#64748b',
        600: '#475569',
        700: '#334155',
        800: '#1e293b',
        900: '#0f172a',
        950: '#080d1a'
      },
      sky: {
        200: '#bae6fd',
        300: '#7dd3fc',
        400: '#38bdf8',
        500: '#0ea5e9',
        600: '#0284c7'
      },
      violet: {
        200: '#ddd6fe',
        300: '#c4b5fd',
        400: '#a78bfa',
        500: '#8b5cf6',
        600: '#7c3aed'
      },
      emerald: {
        50: '#ecfdf5',
        200: '#a7f3d0',
        300: '#6ee7b7',
        400: '#34d399',
        500: '#10b981',
        600: '#059669',
        700: '#047857'
      },
      amber: {
        200: '#fde68a',
        300: '#fcd34d',
        400: '#fbbf24',
        500: '#f59e0b',
        600: '#d97706'
      },
      rose: {
        300: '#fda4af',
        400: '#fb7185',
        500: '#f43f5e',
        600: '#e11d48'
      },
      red: {
        400: '#f87171',
        500: '#ef4444',
        600: '#dc2626'
      },
      yellow: {
        400: '#facc15',
        500: '#eab308'
      }
    },
    fontFamily: {
      display: ['"Archivo"', 'system-ui', 'sans-serif'],
      mono: ['"JetBrains Mono"', 'ui-monospace', 'monospace']
    }
  }},
  plugins: []
};
