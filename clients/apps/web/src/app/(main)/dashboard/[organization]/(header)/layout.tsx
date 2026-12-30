import ImpersonationBanner from '@/components/Impersonation/ImpersonationBanner'
import DashboardLayout from '@/components/Layout/DashboardLayout'
import { SidebarProvider } from '@polar-sh/ui/components/ui/sidebar'

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <ImpersonationBanner />
      <SidebarProvider open className="min-h-0 grow md:overflow-clip">
        <DashboardLayout>{children}</DashboardLayout>
      </SidebarProvider>
    </>
  )
}
