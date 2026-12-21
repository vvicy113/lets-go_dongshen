/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        terminal: {
          bg: '#090C12',
          surface: '#111622',
          elevated: '#171E2E',
          border: '#232C3F',
          hover: '#1E273B',
        },
        ashare: {
          up: '#EF4444',
          down: '#10B981',
          gold: '#F59E0B',
          cyan: '#06B6D4',
          purple: '#A855F7',
        },
      },
      fontFamily: {
        sans: ['"Inter"', '"PingFang SC"', '"Microsoft YaHei"', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', '"SF Mono"', 'ui-monospace', 'monospace'],
      },
    },
  },
  plugins: [],
};
