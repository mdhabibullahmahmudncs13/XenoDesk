import { AdminBusinessDetail } from "../../../../components/admin/AdminBusinessDetail";

/**
 * One tenant, in detail.
 *
 * Next.js 16 delivers dynamic route parameters as a promise, so the page
 * awaits them before handing the id to the client component.
 */
export default async function AdminBusinessDetailPage({
  params,
}: {
  params: Promise<{ business_id: string }>;
}) {
  const { business_id } = await params;
  return <AdminBusinessDetail businessId={business_id} />;
}
