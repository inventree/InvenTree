export async function getFeature({ featureContext }) {
  const { ref, file, getBlob } = featureContext;

  const text = await (await getBlob()).text();
  const delimiter = file.extension === 'tsv' ? '\t' : ',';

  const rows = text
    .split(/\r?\n/)
    .filter((line) => line.length > 0)
    .map((line) => line.split(delimiter));

  const table = document.createElement('table');
  table.style.borderCollapse = 'collapse';
  table.style.fontSize = '0.875rem';

  rows.slice(0, 1000).forEach((row, index) => {
    const tr = document.createElement('tr');
    row.forEach((cell) => {
      const td = document.createElement(index === 0 ? 'th' : 'td');
      td.textContent = cell;
      td.style.border = '1px solid var(--mantine-color-default-border)';
      td.style.padding = '2px 6px';
      tr.appendChild(td);
    });
    table.appendChild(tr);
  });

  ref.replaceChildren(table);

  return () => ref.replaceChildren();
}
