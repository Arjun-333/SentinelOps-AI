/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        cyber: {
          bg: "var(--cyber-bg)",
          card: "var(--glass-bg)",
          border: "var(--cyber-border)",
          activeBorder: "var(--threat-border)",
          green: "var(--cyber-green)",
          amber: "var(--cyber-amber)",
          red: "var(--cyber-red)",
          blue: "var(--cyber-blue)",
          purple: "var(--cyber-purple)",
        },
      },
      boxShadow: {
        "glow-green": "0 0 15px var(--threat-primary-glow)",
        "glow-amber": "0 0 15px rgba(245, 158, 11, 0.25)",
        "glow-red": "0 0 15px rgba(239, 68, 68, 0.35)",
        "glow-blue": "0 0 15px var(--threat-primary-glow)",
        "glow-purple": "0 0 15px var(--threat-primary-glow)",
      },
      fontFamily: {
        mono: ["var(--theme-font-mono)", "JetBrains Mono", "Fira Code", "monospace"],
        sans: ["var(--theme-font)", "Inter", "Outfit", "sans-serif"],
      },
    },
  },
  plugins: [],
};
