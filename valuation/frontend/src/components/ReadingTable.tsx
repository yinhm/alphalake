import { useLayoutEffect, useRef, type ComponentProps } from 'react';
import './ReadingTable.css';

// Reuse the rendered headings, including dynamic dates and account names, when rows reflow.
export default function ReadingTable(props: ComponentProps<'table'>) {
  const ref = useRef<HTMLTableElement>(null);
  useLayoutEffect(() => {
    const table = ref.current!;
    const headings = Array.from(table.tHead!.rows[0].cells, cell =>
      cell.title || cell.querySelector('input')?.value || cell.textContent || '');
    for (const row of table.tBodies[0].rows) {
      for (const cell of row.cells) {
        cell.dataset.label = cell.colSpan === 1 ? headings[cell.cellIndex] : '';
      }
    }
  });
  return <table {...props} ref={ref} className={`reading-table ${props.className ?? ''}`} />;
}
