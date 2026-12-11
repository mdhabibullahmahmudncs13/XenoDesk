import { AdminLogs } from "../../../../components/admin/AdminLogs";

/**
 * One log view.
 *
 * The view name is a fixed set of seven, but the component checks the
 * operator's permissions against the descriptors the API returns, so an
 * unknown name simply shows no permitted tabs rather than an error page.
 */
export default async function AdminLogViewPage({
  params,
}: {
  params: Promise<{ view_name: string }>;
}) {
  const { view_name } = await params;
  return <AdminLogs viewName={view_name} />;
}
