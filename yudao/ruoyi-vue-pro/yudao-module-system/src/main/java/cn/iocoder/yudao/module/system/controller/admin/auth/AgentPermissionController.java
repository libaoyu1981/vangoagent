package cn.iocoder.yudao.module.system.controller.admin.auth;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.enums.CommonStatusEnum;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.datapermission.core.annotation.DataPermission;
import cn.iocoder.yudao.module.system.controller.admin.auth.vo.AgentPermissionRespVO;
import cn.iocoder.yudao.module.system.dal.dataobject.permission.MenuDO;
import cn.iocoder.yudao.module.system.dal.dataobject.permission.RoleDO;
import cn.iocoder.yudao.module.system.dal.dataobject.user.AdminUserDO;
import cn.iocoder.yudao.module.system.service.permission.MenuService;
import cn.iocoder.yudao.module.system.service.permission.PermissionService;
import cn.iocoder.yudao.module.system.service.permission.RoleService;
import cn.iocoder.yudao.module.system.service.user.AdminUserService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.annotation.Resource;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;
import static cn.iocoder.yudao.framework.common.util.collection.CollectionUtils.convertSet;
import static cn.iocoder.yudao.framework.security.core.util.SecurityFrameworkUtils.getLoginUserId;

@Tag(name = "管理后台 - Agent 权限")
@RestController
@RequestMapping("/system/auth")
@Validated
public class AgentPermissionController {

    @Resource
    private AdminUserService userService;
    @Resource
    private RoleService roleService;
    @Resource
    private MenuService menuService;
    @Resource
    private PermissionService permissionService;

    @GetMapping("/get-agent-permission")
    @Operation(summary = "获取 Agent 平台权限快照")
    @DataPermission(enable = false)
    public CommonResult<AgentPermissionRespVO> getAgentPermission() {
        Long userId = getLoginUserId();
        AdminUserDO user = userService.getUser(userId);
        if (user == null) {
            return success(null);
        }

        Set<Long> roleIds = permissionService.getUserRoleIdListByUserId(userId);
        List<RoleDO> roles = CollUtil.isEmpty(roleIds) ? Collections.emptyList() : roleService.getRoleList(roleIds);
        roles.removeIf(role -> !CommonStatusEnum.ENABLE.getStatus().equals(role.getStatus()));

        Set<String> roleCodes = convertSet(roles, RoleDO::getCode);
        Set<Long> menuIds = CollUtil.isEmpty(roles)
                ? Collections.emptySet()
                : permissionService.getRoleMenuListByRoleId(convertSet(roles, RoleDO::getId));
        List<MenuDO> menuList = CollUtil.isEmpty(menuIds)
                ? Collections.emptyList()
                : menuService.filterDisableMenus(menuService.getMenuList(menuIds));
        Set<String> permissions = convertSet(menuList, MenuDO::getPermission);
        permissions.removeIf(StrUtil::isBlank);

        Map<String, Object> scopes = new LinkedHashMap<>();
        scopes.put("deptId", user.getDeptId());
        scopes.put("dataScope", resolveAgentDataScope(roles));

        return success(AgentPermissionRespVO.builder()
                .userId(userId)
                .roles(roleCodes)
                .permissions(permissions)
                .deptId(user.getDeptId())
                .dataScope(resolveAgentDataScope(roles))
                .scopes(scopes)
                .regionScope("")
                .build());
    }

    private String resolveAgentDataScope(List<RoleDO> roles) {
        if (CollUtil.isEmpty(roles)) {
            return "NONE";
        }
        for (RoleDO role : roles) {
            if (role.getDataScope() != null && role.getDataScope() == 1) {
                return "ALL";
            }
        }
        return "ORG";
    }
}
