import './SiteHeader.css';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { adminWhoami } from '../api/client';
import { Menu, BookOpen, FileText, ChartNoAxesCombined, ListFilter, Building2, Wallet } from 'lucide-react';

// Order reflects the valuation workflow: inputs → adjustments & WACC → outputs → cross-checks.
const NAV = [
  // Inputs & data prep
  { to: '/input',             label: '1. Input Sheet' },
  { to: '/ttm',               label: '2. Trailing 12 Month' },
  // Adjustments & Cost of Capital
  { to: '/rd',                label: '3. R&D Converter' },
  { to: '/leases',            label: '4. Lease Converter' },
  { to: '/rating',            label: '5. Synthetic Rating' },
  { to: '/wacc',              label: '6. Cost of Capital' },
  { to: '/failure',           label: '7. Failure Rate' },
  { to: '/options',           label: '8. Option Value' },
  // Valuation output
  { to: '/valuation-output',  label: '9. Valuation Output' },
  { to: '/summary',           label: '10. Summary Sheet' },
  { to: '/stories',           label: '11. Stories to Numbers' },
  { to: '/picture',           label: '12. Valuation as Picture' },
  // Cross-checks & references
  { to: '/relative',          label: '13. Relative Valuation' },
  { to: '/diagnostics',       label: '14. Diagnostics' },
  { to: '/answers',           label: '15. Answer Keys' },
];

const sections = [
  {to:'/stock', label:'个股', Icon:Building2},
  {to:'/macro', label:'宏观', Icon:ChartNoAxesCombined},
  {to:'/screen?watch', label:'选股', Icon:ListFilter},
  {to:'/research', label:'研究报告', Icon:FileText},
  {to:'/portfolio', label:'投资组合', Icon:Wallet},
  {to:'/knowledge', label:'知识库', Icon:BookOpen},
];

export default function SiteHeader() {
  const { pathname } = useLocation();
  const [adminVisible, setAdminVisible] = useState(false);
  useEffect(() => {
    adminWhoami().then((w) => setAdminVisible(w.configured)).catch(() => setAdminVisible(false));
  }, []);

  return (
    <header className="site-header" data-knowledge-ignore>
      <nav aria-label="主要页面">
        <Link className="site-brand" aria-label="AlphaLake" to="/stock">
          <svg width="28" height="26" viewBox="0 0 28 26" aria-hidden="true" fill="currentColor">
            <path d="M0 23 12 2h5L5 23Z M9 23l7-12 2.5 4.4-4.4 7.6Z" />
            <path d="m19 6 9 17h-6l-6-11Z" fill="#53d4c9"/>
          </svg><span>AlphaLake</span>
        </Link>
        {sections.map(({to,label,Icon})=><NavLink key={to} to={to}><Icon size={15}/>{label}</NavLink>)}
        <details key={pathname} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open=false}}
          onKeyDown={e=>{if(e.key==='Escape'){e.currentTarget.open=false;e.currentTarget.querySelector('summary')?.focus()}}}>
          <summary aria-label="估值工作表"><Menu size={16}/><span>估值工作表</span></summary>
          <div onClick={e=>{
            if(e.target instanceof Element && e.target.closest('a')) e.currentTarget.closest('details')!.open=false
          }}>{NAV.map(({to,label})=><NavLink key={to} to={to}>{label}</NavLink>)}
            {adminVisible&&<NavLink to="/admin">数据源管理</NavLink>}
          </div>
        </details>
      </nav>
    </header>
  );
}
