import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const root = path.dirname(new URL(import.meta.url).pathname);
const evidence = path.join(root, 'evidence');
const read = (name) => fs.readFileSync(path.join(evidence, name), 'utf8');
const index = read('slfa_model3d_index.html');
const unique = (values) => [...new Set(values)];
const modelPages = unique([...index.matchAll(/href=["'](https:\/\/www\.sl-fa\.com\/model3D_info\/[^"']+)["']/g)].map((m) => m[1]));
const categoryPages = unique([...index.matchAll(/href=["'](https:\/\/www\.sl-fa\.com\/model3D_list\/[^"']+)["']/g)].map((m) => m[1]));
const candidates = modelPages.map((url) => ({
  source: 'sl-fa.com',
  source_page: 'https://www.sl-fa.com/model3D_list.html',
  url,
  kind: 'model_detail_page',
  status: 'not_downloaded_login_required_on_inspected_example',
  direct_file_url: null,
  license_status: 'not_an_open_dataset_license',
}));

const evidenceFiles = fs.readdirSync(evidence).sort().map((name) => {
  const bytes = fs.readFileSync(path.join(evidence, name));
  return {
    path: path.join(evidence, name),
    bytes: bytes.length,
    sha256: crypto.createHash('sha256').update(bytes).digest('hex'),
    kind: 'audit_evidence_not_cad_model',
  };
});

const audit = {
  checked_date: '2026-11-28',
  collected_cad_models: 0,
  model_download_manifest: [],
  sites: [
    {
      domain: 'fa-part.com',
      canonical_url: 'https://www.fa-part.com/',
      status: 'automated_collection_requires_written_permission',
      public_catalog_claim: '25,000+ CAD models; CAD downloads advertised as free',
      checked_robot_url: 'https://www.fa-part.com/robots.txt',
      robots_observation: 'User-agent: *; empty Disallow',
      terms_url: 'https://www.forface3d.com/terms.html',
      decisive_terms: [
        {section: '8.1', evidence: 'fa_part_terms.html', line: 407, finding: 'Automated website access requires express written permission.'},
        {section: '8.1(2)', evidence: 'fa_part_terms.html', line: 413, finding: 'Copying, derivatives, redistribution or public display require express written permission.'},
      ],
      action_taken: 'Stopped automatic catalog traversal after reading restrictions; no protected APIs or login were attempted.',
      direct_public_cad_file_urls: [],
      rights_for_ml_training: 'not_granted_by_public_download_claim',
      recommended_next_step: 'Obtain written permission or manufacturer-provided bulk export and a data-use license.',
    },
    {
      domain: 'sl-fa.com',
      canonical_url: 'https://www.sl-fa.com/',
      status: 'free_download_requires_login_on_inspected_model',
      public_index: 'https://www.sl-fa.com/model3D_list.html',
      inspected_model_page: 'https://www.sl-fa.com/model3D_info/MejvgE0dNlTckmO0O0Ol.html',
      inspected_model_name: 'MPEA_7196.stp',
      advertised_size: '90.18KB',
      inspected_model_finding: 'The page expressly says models can be downloaded free after login.',
      decisive_evidence: {file: 'slfa_model_detail.html', line: 939},
      download_help_url: 'https://www.sl-fa.com/article/helplist/14-18.html',
      download_help_finding: 'Includes an offline-model-library section, but no public bundle URL is exposed in the page text.',
      service_terms_url: 'https://www.sl-fa.com/article/helplist/15-19.html',
      service_terms_finding: 'Inspected service agreement describes product purchases; no open data/ML training grant was found.',
      checked_robot_url: 'https://www.sl-fa.com/robots.txt',
      robots_disallow: ['/admin/', '/modules/', '/.well-known/', '/application/', '/statics/', '/system/', '/*?*'],
      observed_model_detail_urls: modelPages.length,
      observed_category_urls: categoryPages.length,
      action_taken: 'Saved public index and one detail page, skipped query URLs and prohibited paths, did not invoke login-gated download endpoint.',
      direct_public_cad_file_urls: [],
      rights_for_ml_training: 'unconfirmed',
      recommended_next_step: 'Ask the site for the offline CAD library and written permission for bulk collection/data use.',
    },
  ],
  public_category_urls: categoryPages,
  evidence_files: evidenceFiles,
};

fs.writeFileSync(path.join(root, 'site_audit.json'), JSON.stringify(audit, null, 2) + '\n');
fs.writeFileSync(path.join(root, 'public_model_pages.json'), JSON.stringify(candidates, null, 2) + '\n');
console.log(JSON.stringify({audit: path.join(root, 'site_audit.json'), model_pages: modelPages.length, category_pages: categoryPages.length, cad_downloads: 0}));
