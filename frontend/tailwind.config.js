/** Quant AI design tokens: flat surfaces, 1px borders, tabular numerals, restrained colour. */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "#0b0d12",
        panel: "#10131a",
        raise: "#161a23",
        line: "#1f2531",
        line2: "#2a3140",
        ink: "#d5d9e2",
        mute: "#8590a3",
        dim: "#5c667a",
        up: "#22b07d",
        down: "#e5484d",
        warn: "#d9a21b",
        info: "#4c8dff",
      },
      fontFamily: {
        sans: ['"Inter"', "-apple-system", "BlinkMacSystemFont", '"SF Pro Text"', '"Segoe UI"', "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', '"SF Mono"', "ui-monospace", "Menlo", "monospace"],
      },
      fontSize: { xs: ["11.5px", "16px"], sm: ["12.5px", "18px"], base: ["13.5px", "20px"] },
      borderRadius: { DEFAULT: "3px", md: "4px" },
    },
  },
  plugins: [],
};
