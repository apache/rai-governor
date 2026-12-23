// The admin panel is built in only when VITE_ADMIN_PANEL_ENABLED is true.
// The route and the menu's link to it both ask here, so one can't exist
// without the other.
export const isAdminPanelEnabled = () => {
  const envValue = import.meta.env.VITE_ADMIN_PANEL_ENABLED ?? 'false';
  return envValue.toString().toLowerCase() === 'true';
};
