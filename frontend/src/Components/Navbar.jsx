import React, { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useDispatch } from "react-redux";
import { addActiveItem } from "../Redux/Slice/Navslice";
import { OBSERVABILITY_TABS } from "./Monitoring/Observability";
import {
  Button,
  Drawer,
  IconButton,
  Box,
  Menu,
  MenuItem,
  Typography,
  Divider,
} from "@mui/material";
import MenuIcon from "@mui/icons-material/Menu";
import CloseIcon from "@mui/icons-material/Close";
import KeyboardArrowDownIcon from "@mui/icons-material/KeyboardArrowDown";
import logo from "../assets/images/logo.png";
import "../assets/css/Navbar.css";

const drawerWidth = 280;

const navGroups = [
  {
    key: "ground-truth",
    label: "Ground Truth",
    path: "/ground-truth",
  },
  {
    key: "evaluation",
    label: "Evaluation",
    children: [
      { key: "eval-studio", text: "Studio", path: "/evaluation" },
      { key: "conversations", text: "Conversations", path: "/conversation-eval" },
      { key: "optimizer", text: "Prompt Optimizer", path: "/evaluation/optimize" },
    ],
  },
  {
    // ADR-028 Phase 3 iter 94 — expose the four canonical Observability tabs
    // as Navbar sub-entries so users can deep-link from the menu instead of
    // having to land on /observability first and then switch tabs. Source of
    // truth is OBSERVABILITY_TABS — keeps labels in sync with iter 92/93.
    key: "observability",
    label: "Observability",
    children: OBSERVABILITY_TABS.map((t) => ({
      key: `observability-${t.key}`,
      text: t.label,
      path: `/observability?tab=${t.key}`,
      description: t.description,
    })),
  },
  {
    key: "registry",
    label: "Registry",
    children: [
      { key: "registry-models", text: "Models", path: "/registry" },
      { key: "registry-abtesting", text: "A/B Testing", path: "/registry?tab=1" },
      { key: "registry-comparison", text: "Comparison", path: "/registry?tab=2" },
      { key: "registry-agents", text: "Agents (A2A / MCP / Custom)", path: "/registry?tab=3" },
    ],
  },
  {
    key: "load-test",
    label: "Load Test",
    path: "/load-test",
  },
  {
    key: "reports",
    label: "Reports",
    path: "/reports",
  },
  {
    key: "admin",
    label: "Admin",
    path: "/admin",
  },
  // ADR-028 Phase 3 iter 138 — surface the developer-journey landing page
  // (Components/Help/Help.jsx) from the nav so user-guide docs are reachable
  // from inside the running app rather than only via GitHub.
  {
    key: "help",
    label: "Help",
    path: "/help",
  },
];

// Active-state helper that compares both pathname and (when relevant) query
// params. Needed because multiple children can share a pathname but differ by
// ?tab= (Observability, Models-connections). A plain pathname equality check
// would light up every sibling at once.
export function isChildActive(currentPath, currentSearch, childPath) {
  const [childPathname, childQuery] = childPath.split("?");
  if (currentPath !== childPathname) return false;
  if (!childQuery) return true;
  const current = new URLSearchParams(currentSearch);
  const target = new URLSearchParams(childQuery);
  for (const [key, value] of target.entries()) {
    if (current.get(key) !== value) return false;
  }
  return true;
}

function DesktopNavGroup({
  group,
  active,
  menuAnchor,
  activeMenu,
  currentPath,
  currentSearch,
  onMenuOpen,
  onMenuClose,
  onNavClick,
}) {
  if (group.children) {
    return (
      <React.Fragment key={group.key}>
        <Button
          onClick={(e) => onMenuOpen(e, group.key)}
          endIcon={<KeyboardArrowDownIcon />}
          className="!capitalize !text-[14px]"
          sx={{
            borderBottom: active ? "2px solid #1976d2" : "2px solid transparent",
            borderRadius: 0,
            color: active ? "#1976d2" : "black",
            fontWeight: active ? "bold" : "normal",
            minWidth: "auto",
            px: 1.5,
          }}
        >
          {group.label}
        </Button>
        <Menu
          anchorEl={menuAnchor}
          open={activeMenu === group.key}
          onClose={onMenuClose}
          anchorOrigin={{ vertical: "bottom", horizontal: "left" }}
          transformOrigin={{ vertical: "top", horizontal: "left" }}
        >
          {group.children.map((child) => (
            <MenuItem
              key={child.key}
              onClick={() => onNavClick(child.path)}
              selected={isChildActive(currentPath, currentSearch, child.path)}
              title={child.description}
              sx={{ fontSize: "0.875rem" }}
            >
              {child.text}
            </MenuItem>
          ))}
        </Menu>
      </React.Fragment>
    );
  }

  return (
    <Button
      key={group.key}
      onClick={() => onNavClick(group.path)}
      className="!capitalize !text-[14px]"
      sx={{
        borderBottom: active ? "2px solid #1976d2" : "2px solid transparent",
        borderRadius: 0,
        color: active ? "#1976d2" : "black",
        fontWeight: active ? "bold" : "normal",
        minWidth: "auto",
        px: 1.5,
      }}
    >
      {group.label}
    </Button>
  );
}

function MobileNavGroup({ group, currentPath, currentSearch, onNavClick }) {
  if (group.children) {
    return (
      <Box key={group.key} sx={{ mb: 1 }}>
        <Typography
          variant="caption"
          sx={{ px: 1, py: 0.5, color: "text.secondary", fontWeight: 600 }}
        >
          {group.label}
        </Typography>
        {group.children.map((child) => {
          const childActive = isChildActive(currentPath, currentSearch, child.path);
          return (
            <Button
              key={child.key}
              onClick={() => onNavClick(child.path)}
              fullWidth
              className="!capitalize !text-[14px] !justify-start"
              title={child.description}
              sx={{
                borderRadius: 0,
                borderLeft: childActive
                  ? "3px solid #1976d2"
                  : "3px solid transparent",
                color: childActive ? "#1976d2" : "black",
                fontWeight: childActive ? "bold" : "normal",
                pl: 3,
              }}
            >
              {child.text}
            </Button>
          );
        })}
        <Divider sx={{ my: 0.5 }} />
      </Box>
    );
  }

  return (
    <Button
      key={group.key}
      onClick={() => onNavClick(group.path)}
      fullWidth
      className="!capitalize !text-[14px] !justify-start"
      sx={{
        borderRadius: 0,
        borderLeft: currentPath === group.path ? "3px solid #1976d2" : "3px solid transparent",
        color: currentPath === group.path ? "#1976d2" : "black",
        fontWeight: currentPath === group.path ? "bold" : "normal",
        mb: 0.5,
      }}
    >
      {group.label}
    </Button>
  );
}

export default function NavBar() {
  const dispatch = useDispatch();
  const location = useLocation();
  const currentPath = location.pathname;
  const currentSearch = location.search;
  const navigate = useNavigate();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState(null);
  const [activeMenu, setActiveMenu] = useState(null);

  const handleNavClick = (path) => {
    navigate(path);
    dispatch(addActiveItem(path));
    setDrawerOpen(false);
    setMenuAnchor(null);
    setActiveMenu(null);
  };

  const handleMenuOpen = (event, groupKey) => {
    setMenuAnchor(event.currentTarget);
    setActiveMenu(groupKey);
  };

  const handleMenuClose = () => {
    setMenuAnchor(null);
    setActiveMenu(null);
  };

  const isGroupActive = (group) => {
    if (group.path) return currentPath === group.path;
    if (group.children) {
      return group.children.some((child) => {
        const childPathname = child.path.split("?")[0];
        return currentPath === childPathname;
      });
    }
    return false;
  };

  const renderDesktopNav = () => (
    <Box className="justify-between items-center shadow-lg w-full p-[15px] hidden md:flex">
      <Box className="flex ps-1">
        <Box className="bg-white cursor-pointer" onClick={() => handleNavClick("/ground-truth")}>
          <img src={logo} alt="logo" height={50} width={110} />
        </Box>
      </Box>
      <Box className="flex items-center gap-1">
        {navGroups.map((group) => (
          <DesktopNavGroup
            key={group.key}
            group={group}
            active={isGroupActive(group)}
            menuAnchor={menuAnchor}
            activeMenu={activeMenu}
            currentPath={currentPath}
            currentSearch={currentSearch}
            onMenuOpen={handleMenuOpen}
            onMenuClose={handleMenuClose}
            onNavClick={handleNavClick}
          />
        ))}
      </Box>
    </Box>
  );

  const renderMobileDrawer = () => (
    <>
      <Box className="md:hidden">
        <Box className="flex justify-between items-center shadow-lg w-full p-[15px]">
          <Box className="flex ps-1">
            <Box className="bg-white">
              <img src={logo} alt="logo" height={50} width={110} />
            </Box>
          </Box>
          <IconButton edge="end" onClick={() => setDrawerOpen(true)}>
            <MenuIcon />
          </IconButton>
        </Box>
      </Box>
      <Drawer
        anchor="right"
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        sx={{
          "& .MuiDrawer-paper": {
            width: drawerWidth,
            backgroundColor: "#fff",
            padding: "20px",
          },
        }}
      >
        <Box sx={{ display: "flex", justifyContent: "flex-end" }}>
          <IconButton onClick={() => setDrawerOpen(false)}>
            <CloseIcon />
          </IconButton>
        </Box>
        <Box>
          {navGroups.map((group) => (
            <MobileNavGroup
              key={group.key}
              group={group}
              currentPath={currentPath}
              currentSearch={currentSearch}
              onNavClick={handleNavClick}
            />
          ))}
        </Box>
      </Drawer>
    </>
  );

  return (
    <Box>
      {renderDesktopNav()}
      {renderMobileDrawer()}
    </Box>
  );
}
