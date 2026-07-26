package cn.iocoder.yudao.module.mdm.enums;

import cn.iocoder.yudao.framework.common.exception.ErrorCode;

/**
 * MDM 主数据管理 错误码枚举类
 *
 * mdm 系统，使用 1-050-000-000 段
 */
public interface ErrorCodeConstants {

    // ========== 组织机构 1-050-000-000 ==========
    ErrorCode ORG_NOT_EXISTS = new ErrorCode(1_050_000_000, "组织机构不存在");
    ErrorCode ORG_CODE_DUPLICATE = new ErrorCode(1_050_000_001, "已存在编码为【{}】的组织机构");
    ErrorCode ORG_NAME_DUPLICATE = new ErrorCode(1_050_000_002, "已存在名称为【{}】的组织机构");
    ErrorCode ORG_EXISTS_CHILDREN = new ErrorCode(1_050_000_003, "存在下级组织，无法删除");
    ErrorCode ORG_PARENT_NOT_EXISTS = new ErrorCode(1_050_000_004, "上级组织编码【{}】不存在");
    ErrorCode ORG_PARENT_SELF = new ErrorCode(1_050_000_005, "上级组织不能是自己");
    ErrorCode ORG_PARENT_CODE_REQUIRED = new ErrorCode(1_050_000_006, "非根节点必须填写上级编码");

    // ========== 加油站 1-050-001-000 ==========
    ErrorCode STATION_NOT_EXISTS = new ErrorCode(1_050_001_000, "加油站不存在");
    ErrorCode STATION_CODE_DUPLICATE = new ErrorCode(1_050_001_001, "已存在编码为【{}】的加油站");
    ErrorCode STATION_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_001_002, "导入加油站数据不能为空");

    // ========== 油品 1-050-002-000 ==========
    ErrorCode OIL_PRODUCT_NOT_EXISTS = new ErrorCode(1_050_002_000, "油品不存在");
    ErrorCode OIL_PRODUCT_CODE_DUPLICATE = new ErrorCode(1_050_002_001, "已存在编码为【{}】的油品");
    ErrorCode OIL_PRODUCT_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_002_002, "导入油品数据不能为空");

    // ========== 非油品 1-050-003-000 ==========
    ErrorCode NON_OIL_PRODUCT_NOT_EXISTS = new ErrorCode(1_050_003_000, "非油品不存在");
    ErrorCode NON_OIL_PRODUCT_BARCODE_DUPLICATE = new ErrorCode(1_050_003_001, "已存在条码为【{}】的非油品");
    ErrorCode NON_OIL_PRODUCT_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_003_002, "导入非油品数据不能为空");

    // ========== 会员 1-050-004-000 ==========
    ErrorCode MEMBER_NOT_EXISTS = new ErrorCode(1_050_004_000, "会员不存在");
    ErrorCode MEMBER_CUSTOMER_ID_DUPLICATE = new ErrorCode(1_050_004_001, "已存在客户编号为【{}】的会员");
    ErrorCode MEMBER_DUAL_MEMBERSHIP_INCOMPLETE = new ErrorCode(1_050_004_002, "双会员类型必须同时填写交投会员号和石化卡号");
    ErrorCode MEMBER_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_004_003, "导入会员数据不能为空");

    // ========== 支付方式 1-050-005-000 ==========
    ErrorCode PAY_METHOD_NOT_EXISTS = new ErrorCode(1_050_005_000, "支付方式不存在");
    ErrorCode PAY_METHOD_CODE_DUPLICATE = new ErrorCode(1_050_005_001, "已存在编码为【{}】的支付方式");
    ErrorCode PAY_METHOD_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_005_002, "导入支付方式数据不能为空");

    // ========== 班次 1-050-006-000 ==========
    ErrorCode SHIFT_NOT_EXISTS = new ErrorCode(1_050_006_000, "班次不存在");
    ErrorCode SHIFT_CODE_DUPLICATE = new ErrorCode(1_050_006_001, "已存在编码为【{}】的班次");
    ErrorCode SHIFT_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_006_002, "导入班次数据不能为空");

    // ========== 油罐 1-050-007-000 ==========
    ErrorCode TANK_NOT_EXISTS = new ErrorCode(1_050_007_000, "油罐不存在");
    ErrorCode TANK_CODE_DUPLICATE = new ErrorCode(1_050_007_001, "已存在编码为【{}】的油罐");
    ErrorCode TANK_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_007_002, "导入油罐数据不能为空");

    // ========== 油枪 1-050-008-000 ==========
    ErrorCode GUN_NOT_EXISTS = new ErrorCode(1_050_008_000, "油枪不存在");
    ErrorCode GUN_CODE_DUPLICATE = new ErrorCode(1_050_008_001, "已存在编码为【{}】的油枪");
    ErrorCode GUN_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_008_002, "导入油枪数据不能为空");

    // ========== 订单映射 1-050-009-000 ==========
    ErrorCode ORDER_MAPPING_NOT_EXISTS = new ErrorCode(1_050_009_000, "订单映射不存在");
    ErrorCode ORDER_MAPPING_UNIFIED_ORDER_ID_DUPLICATE = new ErrorCode(1_050_009_001, "已存在统一订单号为【{}】的映射");
    ErrorCode ORDER_MAPPING_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_009_002, "导入订单映射数据不能为空");

    // ========== 标签分类 1-050-010-000 ==========
    ErrorCode STATION_TAG_CATEGORY_NOT_EXISTS = new ErrorCode(1_050_010_000, "标签分类不存在");
    ErrorCode STATION_TAG_CATEGORY_CODE_DUPLICATE = new ErrorCode(1_050_010_001, "已存在编码为【{}】的标签分类");
    ErrorCode STATION_TAG_CATEGORY_HAS_CHILDREN = new ErrorCode(1_050_010_002, "该分类下存在标签定义，无法删除");

    // ========== 标签定义 1-050-011-000 ==========
    ErrorCode STATION_TAG_DEFINE_NOT_EXISTS = new ErrorCode(1_050_011_000, "标签定义不存在");
    ErrorCode STATION_TAG_DEFINE_KEY_DUPLICATE = new ErrorCode(1_050_011_001, "已存在标签键为【{}】的标签定义");
    ErrorCode STATION_TAG_DEFINE_IMPORT_LIST_IS_EMPTY = new ErrorCode(1_050_011_002, "导入标签定义数据不能为空");

    // ========== 标签值 1-050-012-000 ==========
    ErrorCode STATION_TAG_VALUE_STATION_NOT_EXISTS = new ErrorCode(1_050_012_000, "油站不存在，无法保存标签值");

}
