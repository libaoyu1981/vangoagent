export function defaultSkillInstallPackageId(project: string): string {
  const projectKey = project.trim();
  if (!projectKey) return '';
  if (projectKey === 'baixingle') return 'arkclaw-baixingle';
  return `builtin-${projectKey}`;
}

export function skillInstallQuery(
  project: string,
  options: { overwrite?: boolean; packageId?: string } = {},
): string {
  const params = new URLSearchParams();
  const projectKey = project.trim();
  const packageId =
    options.packageId?.trim() || defaultSkillInstallPackageId(projectKey);
  if (projectKey) params.set('project', projectKey);
  if (packageId) params.set('package_id', packageId);
  if (options.overwrite) params.set('overwrite', 'true');
  return params.toString();
}

export function skillInstallPath(
  basePath: string,
  project: string,
  options: { overwrite?: boolean; packageId?: string } = {},
): string {
  const query = skillInstallQuery(project, options);
  return query ? `${basePath}?${query}` : basePath;
}
