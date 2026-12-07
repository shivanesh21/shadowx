/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['Fira Code', 'ui-monospace', 'SFMono-Regular', 'Consolas', 'monospace'],
      },
      colors: {
        // Cool graphite scale. Overriding `gray` keeps every existing screen
        // consistent without restyling each class by hand.
        gray: {
          50: '#F6F8FB',
          100: '#EDF1F7',
          200: '#DCE3ED',
          300: '#B9C3D3',
          400: '#8D99AC',
          500: '#68748A',
          600: '#4C5669',
          700: '#343D4D',
          800: '#232A37',
          900: '#141922',
          950: '#0B0E14',
        },
        factory: {
          ink: '#07090D',
          panel: '#0F131A',
          raised: '#161B24',
          line: '#232A37',
          accent: '#6366F1',
          cyan: '#22D3EE',
          emerald: '#34D399',
          amber: '#FBBF24',
          rose: '#FB7185',
        },
      },
      borderRadius: {
        xl: '0.875rem',
        '2xl': '1.125rem',
      },
      boxShadow: {
        panel: '0 1px 0 0 rgba(255,255,255,0.03) inset, 0 10px 30px -18px rgba(0,0,0,0.9)',
        lift: '0 18px 40px -24px rgba(0,0,0,0.95)',
      },
      keyframes: {
        shimmer: {
          '0%': { backgroundPosition: '-400px 0' },
          '100%': { backgroundPosition: '400px 0' },
        },
      },
      animation: {
        'pulse-fast': 'pulse 1.6s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'spin-slow': 'spin 8s linear infinite',
        shimmer: 'shimmer 1.4s linear infinite',
      },
    },
  },
  plugins: [],
}
