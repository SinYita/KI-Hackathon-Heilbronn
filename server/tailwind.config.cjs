module.exports = {
      theme: {
        extend: {
          fontFamily: {
            sans: ['"Noto Sans"', 'ui-sans-serif', 'system-ui', 'sans-serif'],
            serif: ['"Noto Serif"', 'Georgia', 'serif'],
          },
          colors: {
            ink: { DEFAULT: '#0E4B6E', soft: '#4A6F86', muted: '#7A94A6', faint: '#B0C0CB' },
            paper: { DEFAULT: '#F5F7F9', 2: '#EAEEF2', 3: '#D5DCE3', 4: '#BFC9D3' },
            pine: { DEFAULT: '#0E4B6E', 2: '#134C6E', 3: '#2A6A8E', 4: '#E8F1F6' },
            clay: { DEFAULT: '#E76F51', 2: '#FDEEE9', 3: '#C45A40' },
            gold: { DEFAULT: '#E9C46A', 2: '#FBF6E8', 3: '#B8923A' },
            moss: { DEFAULT: '#5CB85C', 2: '#EAF7EA' },
            cyan: { DEFAULT: '#25B8CD', 2: '#E5F7FA' },
          },
          boxShadow: {
            card: '0 1px 2px rgba(14,75,110,.06), 0 8px 24px rgba(14,75,110,.06)',
            pop: '0 10px 40px rgba(14,75,110,.16)',
          }
        }
      }
    };
module.exports.content = ['./index.html', './batch-scheduling.js', './school-year.js'];
