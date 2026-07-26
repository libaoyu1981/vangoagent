package cn.iocoder.yudao.module.mdm.dal.mysql.nonoilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct.NonOilProductDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface NonOilProductMapper extends BaseMapperX<NonOilProductDO> {

    default PageResult<NonOilProductDO> selectPage(NonOilProductPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<NonOilProductDO>()
                .likeIfPresent(NonOilProductDO::getBarcode, reqVO.getBarcode())
                .likeIfPresent(NonOilProductDO::getProductName, reqVO.getProductName())
                .eqIfPresent(NonOilProductDO::getCategoryLevel1, reqVO.getCategoryLevel1())
                .eqIfPresent(NonOilProductDO::getStatus, reqVO.getStatus())
                .orderByDesc(NonOilProductDO::getId));
    }

    default NonOilProductDO selectByBarcode(String barcode) {
        return selectOne(NonOilProductDO::getBarcode, barcode);
    }

}
