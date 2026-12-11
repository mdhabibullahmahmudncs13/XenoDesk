import { AdminUserDetail } from "../../../../components/admin/AdminUserDetail";

/** One user, in detail. */
export default async function AdminUserDetailPage({
  params,
}: {
  params: Promise<{ user_id: string }>;
}) {
  const { user_id } = await params;
  return <AdminUserDetail userId={user_id} />;
}
